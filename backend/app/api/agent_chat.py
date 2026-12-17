"""Proactive Agent conversational workflow API (`/api/v1/agent/*`).

Account-scoped (NFR-S1), reusing existing trip confirmation, AgentOrchestrator,
Calculation API validation, and atomic version acceptance (BR-06).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.adapters.base import AdapterError, demo_clock, live_clock, live_ready, llm_ready
from app.adapters.travel_adapter import load_demo_options
from app.agent.llm_planner import DeepSeekModelClient
from app.agent.orchestrator import AgentOrchestrator
from app.agent.proactive_agent import (
    apply_quick_action,
    build_missing_info_message,
    build_ready_to_plan_message,
    detect_language,
    diagnose_version,
    merge_draft_from_text,
    missing_required_fields,
    normalize_draft,
)
from app.agent.state import ConfirmedInput
from app.api.deps import CurrentUser, DB
from app.api.trip_inputs import ConfirmTrip, confirmed_fields
from app.db.models import AgentRun, AgentSession, Trip
from app.db.repository import (
    confirm_input,
    finish_candidate,
    get_confirmed_input,
    get_version,
    lock_owned_trip,
    not_found,
    require_owned_trip,
)
from app.services.version_service import accept_version, list_versions

router = APIRouter(prefix="/api/v1/agent", tags=["agent"])


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trip_id: str | None = None
    version_id: str | None = None
    initial_draft: dict[str, Any] | None = None
    initial_message: str | None = None
    language: str | None = None
    model_consent: bool | None = None


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = None
    action_id: str | None = None
    action_payload: dict[str, Any] | None = None
    model_consent: bool | None = None
    auto_plan: bool = True


class PlanSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_consent: bool | None = None


class AcceptSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str | None = None
    idempotency_key: str | None = None


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _owned_session(db: Session, user_id: str, session_id: str) -> AgentSession:
    session = db.scalar(
        select(AgentSession).where(
            AgentSession.id == session_id,
            AgentSession.owner_user_id == user_id,
        )
    )
    if session is None:
        raise not_found("AgentSession")
    return session


def _serialize_session(session: AgentSession, *, latest_version: dict[str, Any] | None = None) -> dict[str, Any]:
    draft = normalize_draft(session.draft_json)
    return {
        "session_id": session.id,
        "trip_id": session.trip_id,
        "language": session.language,
        "stage": session.stage,
        "model_consent": session.model_consent,
        "draft": draft,
        "missing_fields": missing_required_fields(draft),
        "messages": list(session.messages_json or []),
        "last_version_id": session.last_version_id,
        "latest_version": latest_version,
    }


def _run_plan_for_session(
    db: Session,
    user_id: str,
    session: AgentSession,
    *,
    options_loader=None,
    llm_client_override=None,
) -> dict[str, Any]:
    """Confirm current merged draft, run bounded AgentOrchestrator, and diagnose the result."""
    # Serialize concurrent submissions, including a first plan with no trip yet.
    db.execute(update(AgentSession).where(
        AgentSession.id == session.id, AgentSession.owner_user_id == user_id,
    ).values(updated_at=AgentSession.updated_at).execution_options(synchronize_session=False))
    db.refresh(session)
    draft = normalize_draft(session.draft_json)
    missing = missing_required_fields(draft)
    if missing:
        raise HTTPException(
            400,
            detail={
                "code": "INCOMPLETE_INPUT",
                "message": f"Missing required fields: {', '.join(missing)}.",
                "field": missing[0],
            },
        )

    # Validate through the exact same ConfirmTrip contract used by UI-01
    fields = {key: draft[key] for key in (
        "origin", "destination", "start_date", "end_date", "timezone", "budget_amount",
        "currency", "preferences", "fixed_events",
    )}
    try:
        confirm_model = ConfirmTrip.model_validate(fields)
    except ValidationError as exc:
        raise HTTPException(400, detail={
            "code": "INVALID_INPUT", "message": "Invalid trip field.",
            "field": str(exc.errors()[0]["loc"][-1]) if exc.errors()[0]["loc"] else None,
        }) from exc
    validated_fields = confirmed_fields(confirm_model)

    # Ensure Trip exists (reuse linked trip so version history & accepted plan stay intact!)
    if session.trip_id:
        trip = lock_owned_trip(db, user_id, session.trip_id)
        if db.scalar(select(AgentRun.id).where(
            AgentRun.trip_id == trip.id, AgentRun.status.in_(("Queued", "Running")),
        )) is not None:
            raise HTTPException(409, detail={
                "code": "RUN_ACTIVE", "message": "Another run is already active for this trip.", "field": None,
            })
        trip.model_consent = bool(session.model_consent)
        db.flush()
    else:
        trip = Trip(
            owner_user_id=user_id,
            title=draft["destination"] or "Untitled trip",
            raw_goal=None,
            model_consent=bool(session.model_consent),
        )
        db.add(trip)
        db.flush()
        session.trip_id = trip.id

    confirmed_meta = confirm_input(db, user_id, session.trip_id, validated_fields, commit=False)
    confirmed_data = get_confirmed_input(db, user_id, session.trip_id, confirmed_meta["input_version_id"])
    confirmed = ConfirmedInput.model_validate(confirmed_data)

    # Link to previous candidate/accepted version as base_version_id for compare page support
    base_version_id = session.last_version_id
    if base_version_id is None:
        vlist = list_versions(db, user_id, session.trip_id)
        base_version_id = vlist.get("current_accepted_version_id") or (
            vlist["versions"][0]["version_id"] if vlist["versions"] else None
        )

    run = AgentRun(
        trip_id=session.trip_id,
        input_version_id=confirmed.input_version_id,
        base_version_id=base_version_id,
        status="Running",
        planner_mode="deterministic_demo",
        started_at=_utcnow_naive(),
    )
    db.add(run)
    db.flush()
    run_id = run.id
    db.commit()

    owns_llm = llm_client_override is None
    llm_client = (
        llm_client_override
        if llm_client_override is not None
        else (DeepSeekModelClient() if (session.model_consent and llm_ready()) else None)
    )
    loader = options_loader or load_demo_options
    orchestrator = AgentOrchestrator(
        load_options=loader,
        llm_client=llm_client,
        allow_route_network=live_ready() if options_loader is None else False,
    )
    try:
        state, plan_draft = orchestrator.run(
            trip_id=session.trip_id,
            input_version_id=confirmed.input_version_id,
            confirmed=confirmed,
            now=None if live_ready() else demo_clock(),
            run_id=run.id,
            preferences=confirmed.preferences,
            model_consent=bool(session.model_consent),
        )
        run = db.get(AgentRun, run.id, populate_existing=True)
        assert run is not None
        run.external_calls_count = state.external_calls_count
        run.model_calls_count = state.model_calls_count
        run.repair_attempts = state.repair_attempts
        run.estimated_cost_usd = state.estimated_cost_usd
        if state.model_calls_count > 0:
            run.planner_mode = "llm_react"

        if state.status == "Failed" or plan_draft is None:
            run.status = "Failed"
            run.failure_reason = state.failure_reason
            run.finished_at = _utcnow_naive()
            db.commit()
            err_msg = (
                f"规划过程中遇到问题：{state.failure_reason or '未能获取到可用候选'}。你可以尝试调整日期、目的地或稍后重试。"
                if session.language == "zh"
                else f"Planning encountered an issue: {state.failure_reason or 'No available candidates.'} Try adjusting dates or retrying."
            )
            msgs = list(session.messages_json or [])
            msgs.append(
                {
                    "role": "assistant",
                    "kind": "error",
                    "content": err_msg,
                    "options": [
                        {"id": "adjust_dates", "icon": "📅", "label": "调整出行日期" if session.language == "zh" else "Adjust dates", "kind": "input_dates"},
                        {"id": "custom", "icon": "💬", "label": "其他要求" if session.language == "zh" else "Other changes", "kind": "focus_input"},
                    ],
                }
            )
            session.messages_json = msgs
            session.stage = "conflict"
            db.commit()
            return _serialize_session(session)

        finished = finish_candidate(db, user_id, session.trip_id, run.id, plan_draft.model_dump(mode="json"))
        version_id = finished["version_id"]
        version = get_version(db, user_id, session.trip_id, version_id)
        session.last_version_id = version_id
        stage, diag_msg = diagnose_version(confirmed_data, version, session.language)
        session.stage = stage
        msgs = list(session.messages_json or [])
        msgs.append(diag_msg)
        session.messages_json = msgs
        db.commit()
        return _serialize_session(session, latest_version=version)
    except Exception as exc:
        db.rollback()
        failed = db.get(AgentRun, run_id, populate_existing=True)
        if failed is not None and failed.status in {"Queued", "Running"}:
            failed.status = "Failed"
            failed.failure_reason = "Planning failed. Please try again."
            failed.finished_at = _utcnow_naive()
            db.commit()
        if isinstance(exc, AdapterError):
            raise HTTPException(502, detail={"code": "ADAPTER_ERROR", "message": str(exc), "field": None}) from exc
        raise
    finally:
        if owns_llm and llm_client is not None:
            llm_client.close()


@router.post("/sessions", status_code=201)
def create_session(data: CreateSessionRequest, db: DB, user: CurrentUser) -> dict[str, Any]:
    """Create a Proactive Agent session (optionally attached to an existing trip & version)."""
    lang = data.language if data.language in {"zh", "en"} else detect_language(data.initial_message, fallback="zh")
    draft = normalize_draft(data.initial_draft)
    messages: list[dict[str, Any]] = []
    stage = "collecting"
    last_version_id: str | None = None
    latest_version: dict[str, Any] | None = None
    model_consent = bool(data.model_consent)

    if data.trip_id:
        trip = require_owned_trip(db, user.id, data.trip_id)
        if data.model_consent is None:
            model_consent = bool(trip.model_consent)
        if trip.current_input_version_id:
            confirmed_data = get_confirmed_input(db, user.id, trip.id, None)
            draft = normalize_draft(confirmed_data)
            vlist = list_versions(db, user.id, trip.id)
            target_vid = data.version_id or vlist.get("current_accepted_version_id") or (
                vlist["versions"][0]["version_id"] if vlist["versions"] else None
            )
            if target_vid:
                latest_version = get_version(db, user.id, trip.id, target_vid)
                last_version_id = target_vid
                stage, diag = diagnose_version(confirmed_data, latest_version, lang)
                messages.append(diag)

    if data.initial_message and data.initial_message.strip():
        lang = detect_language(data.initial_message, fallback=lang)
        messages.append({"role": "user", "kind": "text", "content": data.initial_message.strip()})
        draft, warnings = merge_draft_from_text(draft, data.initial_message.strip(), use_llm=model_consent)
        missing = missing_required_fields(draft)
        if missing:
            stage = "collecting"
            reply = build_missing_info_message(draft, missing, lang)
            if warnings:
                reply["warnings"] = warnings
            messages.append(reply)
        else:
            stage = "ready_to_plan"
            messages.append(build_ready_to_plan_message(draft, lang))
    elif not messages:
        missing = missing_required_fields(draft)
        has_any_known = any(
            draft.get(k) for k in ("origin", "destination", "start_date", "end_date", "budget_amount", "currency")
        ) or bool(draft.get("preferences")) or bool(draft.get("fixed_events"))
        if missing and has_any_known:
            stage = "collecting"
            messages.append(build_missing_info_message(draft, missing, lang))
        elif missing:
            stage = "collecting"
            messages.append(build_missing_info_message(draft, missing, lang))
        else:
            stage = "ready_to_plan"
            messages.append(build_ready_to_plan_message(draft, lang))

    session = AgentSession(
        owner_user_id=user.id,
        trip_id=data.trip_id,
        language=lang,
        stage=stage,
        model_consent=model_consent,
        draft_json=draft,
        messages_json=messages,
        last_version_id=last_version_id,
    )
    db.add(session)
    db.commit()
    return _serialize_session(session, latest_version=latest_version)


@router.get("/sessions/{session_id}")
def read_session(session_id: str, db: DB, user: CurrentUser) -> dict[str, Any]:
    session = _owned_session(db, user.id, session_id)
    latest_version = None
    if session.trip_id and session.last_version_id:
        try:
            latest_version = get_version(db, user.id, session.trip_id, session.last_version_id)
        except HTTPException:
            latest_version = None
    return _serialize_session(session, latest_version=latest_version)


@router.post("/sessions/{session_id}/message")
def send_message(
    session_id: str,
    data: SendMessageRequest,
    db: DB,
    user: CurrentUser,
) -> dict[str, Any]:
    session = _owned_session(db, user.id, session_id)
    if data.model_consent is not None:
        session.model_consent = data.model_consent

    msgs = list(session.messages_json or [])
    draft = normalize_draft(session.draft_json)
    should_replan = False

    if data.action_id:
        action_label = (data.text or "").strip() or data.action_id.replace("_", " ")
        msgs.append({"role": "user", "kind": "action", "content": action_label, "action_id": data.action_id})
        if data.action_id == "run_plan":
            session.messages_json = msgs
            db.commit()
            return _run_plan_for_session(db, user.id, session)
        draft, ack, should_replan = apply_quick_action(draft, data.action_id, data.action_payload, session.language)
        session.draft_json = draft
        msgs.append({"role": "assistant", "kind": "ack", "content": ack, "options": []})
        session.messages_json = msgs
        if should_replan and data.auto_plan and not missing_required_fields(draft):
            db.commit()
            return _run_plan_for_session(db, user.id, session)
        missing = missing_required_fields(draft)
        if missing:
            session.stage = "collecting"
            msgs.append(build_missing_info_message(draft, missing, session.language))
            session.messages_json = msgs
        db.commit()
        return _serialize_session(session)

    text = (data.text or "").strip()
    if not text:
        raise HTTPException(400, detail={"code": "INVALID_INPUT", "message": "Provide text or action_id.", "field": "text"})

    session.language = detect_language(text, fallback=session.language)
    msgs.append({"role": "user", "kind": "text", "content": text})

    was_complete = not missing_required_fields(draft) and session.last_version_id is not None
    draft, warnings = merge_draft_from_text(draft, text, use_llm=bool(session.model_consent))
    session.draft_json = draft
    missing = missing_required_fields(draft)

    if missing:
        session.stage = "collecting"
        reply = build_missing_info_message(draft, missing, session.language)
        if warnings:
            reply["warnings"] = warnings
        msgs.append(reply)
        session.messages_json = msgs
        db.commit()
        return _serialize_session(session)

    # All required fields present!
    session.messages_json = msgs
    if data.auto_plan and (was_complete or session.stage in {"collecting", "conflict", "review"}):
        db.commit()
        return _run_plan_for_session(db, user.id, session)

    session.stage = "ready_to_plan"
    msgs.append(build_ready_to_plan_message(draft, session.language))
    session.messages_json = msgs
    db.commit()
    return _serialize_session(session)


@router.post("/sessions/{session_id}/plan")
def plan_session(
    session_id: str,
    data: PlanSessionRequest,
    db: DB,
    user: CurrentUser,
) -> dict[str, Any]:
    session = _owned_session(db, user.id, session_id)
    if data.model_consent is not None:
        session.model_consent = data.model_consent
        db.commit()
    return _run_plan_for_session(db, user.id, session)


@router.post("/sessions/{session_id}/accept")
def accept_session_plan(
    session_id: str,
    data: AcceptSessionRequest,
    db: DB,
    user: CurrentUser,
) -> dict[str, Any]:
    """Atomically accept & save the final itinerary from the Proactive Agent modal (BR-06)."""
    session = _owned_session(db, user.id, session_id)
    version_id = data.version_id or session.last_version_id
    if not session.trip_id or not version_id:
        raise HTTPException(
            409,
            detail={"code": "NO_CANDIDATE", "message": "No candidate version available to accept.", "field": None},
        )
    vlist = list_versions(db, user.id, session.trip_id)
    base_accepted = vlist.get("current_accepted_version_id")
    idem_key = data.idempotency_key or f"agent-{session.id}-{version_id}-{uuid4().hex[:8]}"
    now = live_clock() if live_ready() else demo_clock()
    accepted = accept_version(db, user.id, session.trip_id, version_id, base_accepted, idem_key, now)

    msgs = list(session.messages_json or [])
    confirm_text = (
        f"已保存你的最终行程（Version {accepted['version_num']} · Accepted）！你现在可以在主界面导出 HTML / ICS 日历或查看模拟预订交接。"
        if session.language == "zh"
        else f"Saved your final itinerary (Version {accepted['version_num']} · Accepted)! You can now export HTML/ICS or review the simulated handoff."
    )
    msgs.append({"role": "assistant", "kind": "accepted", "content": confirm_text, "options": []})
    session.messages_json = msgs
    session.stage = "accepted"
    db.commit()
    return _serialize_session(session, latest_version=accepted)
