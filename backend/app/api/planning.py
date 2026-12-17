"""规划运行路由（P1 负责，UC-03/04/12）。

- GET  /api/v1/trips/{trip_id}/options                搜索候选选项（每类最多 3 个）
- POST /api/v1/trips/{trip_id}/runs/generate          启动生成运行（202 Queued）
- POST /api/v1/trips/{trip_id}/runs/replan            基于 base_version_id 启动重规划（UC-07）
- GET  /api/v1/trips/{trip_id}/runs/{run_id}          轮询运行状态
- POST /api/v1/trips/{trip_id}/runs/{run_id}/stop     中止运行

所有路由复用账号归属校验；同一行程同时只允许一个 Queued/Running 运行，
否则返回 409 RUN_ACTIVE。
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import AdapterError, demo_clock, live_ready, llm_ready
from app.adapters.travel_adapter import load_demo_options
from app.agent.llm_planner import DeepSeekModelClient
from app.agent.orchestrator import AgentOrchestrator
from app.agent.state import ConfirmedInput, DemoOptions, Run
from app.api.deps import CurrentUser, DB
from app.db.models import AgentRun, ItineraryVersion, Trip
from app.db.repository import (
    finish_candidate,
    get_confirmed_input,
    lock_owned_trip,
    not_found,
    require_owned_trip,
    run_response,
)

router = APIRouter(prefix="/api/v1/trips/{trip_id}", tags=["planning"])

TERMINAL_STATUSES = {"Completed", "Needs attention", "Failed", "Canceled"}
ACTIVE_STATUSES = {"Queued", "Running"}

# run_id -> 正在执行的编排器，供 /stop 在进程内发出中止信号。
_orchestrators: dict[str, AgentOrchestrator] = {}


class GenerateRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_version_id: str


class ReplanRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_version_id: str
    preferences: list[str] = []


def _utcnow() -> datetime:
    # 与 AgentRun 的 DateTime 列一致：存储 UTC 瞬时（naive）。
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _version_id(db: Session, run_id: str) -> str | None:
    return db.scalar(select(ItineraryVersion.id).where(ItineraryVersion.run_id == run_id))


def _run_or_404(db: Session, trip_id: str, run_id: str) -> AgentRun:
    run = db.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.trip_id == trip_id))
    if run is None:
        raise not_found("Run")
    return run


@router.get("/options", response_model=DemoOptions)
def read_options(trip_id: str, db: DB, user: CurrentUser) -> DemoOptions:
    """返回与规划器相同的候选合集（同一份 MOCK 数据）。"""
    require_owned_trip(db, user.id, trip_id)
    confirmed = get_confirmed_input(db, user.id, trip_id, None)
    return _options_for_input(confirmed, db)


def _check_trip_mode(confirmed: dict, db: Session) -> None:
    live_run = db.scalar(select(AgentRun.id).where(AgentRun.trip_id == confirmed["trip_id"],
                         AgentRun.planner_mode.in_(("live_flights", "live_flights_ai"))).limit(1))
    if live_run:
        raise HTTPException(409, detail={"code": "LIVE_SEARCH_REQUIRED", "field": None,
                            "message": "Start a new live flight search to refresh this itinerary."})


def _options_for_input(confirmed: dict, db: Session) -> DemoOptions:
    _check_trip_mode(confirmed, db)
    try:
        return load_demo_options(
            confirmed["origin"],
            confirmed["destination"],
            confirmed["start_date"],
            confirmed["end_date"],
            confirmed["timezone"],
            base_currency=confirmed.get("currency", "CNY"),
        )
    except AdapterError as exc:
        raise HTTPException(
            500, detail={"code": "ADAPTER_ERROR", "message": str(exc), "field": None}
        ) from exc


def _planning_options(confirmed: dict, db: Session) -> DemoOptions | None:
    if live_ready():
        _check_trip_mode(confirmed, db)
        return None  # Provider calls belong in the background worker, outside SQLite write locks.
    options = _options_for_input(confirmed, db)
    if not options.transport:
        raise HTTPException(422, detail={
            "code": "NO_MATCHING_FLIGHTS",
            "message": (
                f"No demo flights match your trip dates ({confirmed['start_date']} to "
                f"{confirmed['end_date']}, {confirmed['timezone']}) for {confirmed['destination']}. "
                "Change the travel dates or destination and try again."
            ),
            "field": "start_date",
        })
    return options


@router.post("/runs/generate", response_model=Run, status_code=202)
def generate_run(
    trip_id: str,
    request: GenerateRun,
    background_tasks: BackgroundTasks,
    db: DB,
    user: CurrentUser,
) -> dict:
    """创建运行并返回 Queued 快照；实际规划在后台任务中执行一次。"""
    require_owned_trip(db, user.id, trip_id)
    # 取得 SQLite 写锁后再读取输入并检查活跃运行，避免并发启动绕过限制。
    lock_owned_trip(db, user.id, trip_id)
    confirmed = get_confirmed_input(db, user.id, trip_id, request.input_version_id)
    active = db.scalar(select(AgentRun).where(
        AgentRun.trip_id == trip_id, AgentRun.status.in_(ACTIVE_STATUSES),
    ))
    if active is not None:
        raise HTTPException(409, detail={
            "code": "RUN_ACTIVE",
            "message": "Another run is already active for this trip.",
            "field": None,
        })

    options = _planning_options(confirmed, db)
    run = AgentRun(
        trip_id=trip_id,
        input_version_id=confirmed["input_version_id"],
        status="Queued",
        planner_mode="deterministic_demo",
    )
    db.add(run)
    db.commit()

    background_tasks.add_task(
        _execute_run, db.get_bind(), run.id, user.id, trip_id, confirmed, options,
    )
    return run_response(run, None)


@router.post("/runs/replan", response_model=Run, status_code=202)
def replan_run(
    trip_id: str,
    request: ReplanRun,
    background_tasks: BackgroundTasks,
    db: DB,
    user: CurrentUser,
) -> dict:
    """基于 ``base_version_id`` 启动有界重规划（UC-07）。

    新候选版本会记录 ``base_version_id`` 供 UI-03 对比差异；当前已接受版本不变，
    只有通过 UC-08 接受后才会切换。确定性路径支持的唯一偏好变更为 ``shorter commute``。
    """
    require_owned_trip(db, user.id, trip_id)
    lock_owned_trip(db, user.id, trip_id)
    base = db.scalar(select(ItineraryVersion).where(
        ItineraryVersion.id == request.base_version_id,
        ItineraryVersion.trip_id == trip_id,
    ))
    if base is None:
        raise not_found("Version")
    confirmed = get_confirmed_input(db, user.id, trip_id, None)
    active = db.scalar(select(AgentRun).where(
        AgentRun.trip_id == trip_id, AgentRun.status.in_(ACTIVE_STATUSES),
    ))
    if active is not None:
        raise HTTPException(409, detail={
            "code": "RUN_ACTIVE",
            "message": "Another run is already active for this trip.",
            "field": None,
        })

    options = _planning_options(confirmed, db)
    run = AgentRun(
        trip_id=trip_id,
        input_version_id=confirmed["input_version_id"],
        base_version_id=request.base_version_id,
        status="Queued",
        planner_mode="deterministic_demo",
    )
    db.add(run)
    db.commit()

    background_tasks.add_task(
        _execute_run, db.get_bind(), run.id, user.id, trip_id, confirmed, options,
        list(dict.fromkeys([*confirmed["preferences"], *request.preferences])),
    )
    return run_response(run, None)


@router.get("/runs/{run_id}", response_model=Run)
def read_run(trip_id: str, run_id: str, db: DB, user: CurrentUser) -> dict:
    require_owned_trip(db, user.id, trip_id)
    run = _run_or_404(db, trip_id, run_id)
    return run_response(run, _version_id(db, run.id))


@router.post("/runs/{run_id}/stop", response_model=Run)
def stop_run(trip_id: str, run_id: str, db: DB, user: CurrentUser) -> dict:
    require_owned_trip(db, user.id, trip_id)
    run = _run_or_404(db, trip_id, run_id)
    if run.status in TERMINAL_STATUSES:
        return run_response(run, _version_id(db, run.id))

    orchestrator = _orchestrators.get(run_id)
    if orchestrator is not None:
        orchestrator.request_stop(run_id)
    run.status = "Canceled"
    run.finished_at = _utcnow()
    db.commit()
    return run_response(run, _version_id(db, run.id))


def _execute_run(
    bind,
    run_id: str,
    user_id: str,
    trip_id: str,
    confirmed_data: dict,
    options: DemoOptions | None,
    preferences: list[str] | None = None,
) -> None:
    """后台任务：执行一次有界规划并原子保存候选版本。

    使用请求会话所在的 engine 新建 Session（测试会覆盖 get_db 的数据库），
    避免后台线程误写生产库。
    """
    with Session(bind=bind) as db:
        run = db.get(AgentRun, run_id)
        if run is None or run.status not in ACTIVE_STATUSES:
            return
        run.status = "Running"
        run.started_at = _utcnow()
        db.commit()

        confirmed = ConfirmedInput.model_validate(confirmed_data)
        # NFR-A6：向 LLM 发送前校验 trip.model_consent。仅当用户授权且配置了 DeepSeek Key 时
        # 才注入 DeepSeekModelClient；否则走确定性降级，零外部模型调用。
        trip = db.get(Trip, trip_id)
        model_consent = bool(trip and trip.model_consent)
        llm_client = DeepSeekModelClient() if (model_consent and llm_ready()) else None
        orchestrator = AgentOrchestrator(
            load_options=load_demo_options if options is None else lambda *_: options,
            llm_client=llm_client,
            allow_route_network=live_ready(),
        )
        _orchestrators[run_id] = orchestrator
        try:
            state, draft = orchestrator.run(
                trip_id=trip_id,
                input_version_id=confirmed.input_version_id,
                confirmed=confirmed,
                now=None if live_ready() else demo_clock(),
                run_id=run_id,
                preferences=preferences,
                model_consent=model_consent,
            )
            run = db.get(AgentRun, run_id, populate_existing=True)
            if run is None or run.status == "Canceled":
                return

            run.external_calls_count = state.external_calls_count
            run.model_calls_count = state.model_calls_count
            run.repair_attempts = state.repair_attempts
            run.estimated_cost_usd = state.estimated_cost_usd
            if state.model_calls_count > 0:
                run.planner_mode = "llm_react"

            if state.status == "Canceled":
                run.status = "Canceled"
                run.finished_at = _utcnow()
                db.commit()
                return
            if state.status == "Failed" or draft is None:
                run.status = "Failed"
                run.failure_reason = state.failure_reason
                run.finished_at = _utcnow()
                db.commit()
                return

            finish_candidate(db, user_id, trip_id, run_id, draft.model_dump(mode="json"))
        except Exception as exc:  # 不静默吞异常：标记 Failed 并保留原因
            db.rollback()
            run = db.get(AgentRun, run_id, populate_existing=True)
            if run is not None and run.status in ACTIVE_STATUSES:
                run.status = "Failed"
                run.failure_reason = str(exc)
                run.finished_at = _utcnow()
                db.commit()
        finally:
            _orchestrators.pop(run_id, None)
            if llm_client is not None:
                llm_client.close()
