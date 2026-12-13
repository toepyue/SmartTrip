"""AgentOrchestrator（P1 负责）。

串起 理解 -> 规划 -> 执行(适配器) -> 观察 -> 校验(计算API) -> 提议 的循环，
在每个动作前校验 RunEnvelope 限额，支持 Stop 中止（UC-12）。

MVP 首轮为确定性路径：一次 load_demo_options（1 次外部调用）+ 一次 plan + 校验，无 LLM。
run() 为同步执行并返回终态 Run；异步后台调度与内存运行存储由 api/planning.py 在接库时装配。
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Callable

from app.agent.deterministic_planner import DeterministicPlanner, PlanOutcome
from app.agent.state import ConfirmedInput, DemoOptions, Draft, Run
from app.config import settings


class RunEnvelopeExceeded(Exception):
    """运行边界被触发（调用次数超限 / 已停止）。"""


class AgentOrchestrator:
    def __init__(
        self,
        planner: DeterministicPlanner | None = None,
        load_options: Callable[..., DemoOptions] | None = None,
    ):
        self.planner = planner or DeterministicPlanner()
        self.load_options = load_options
        self._canceled: set[str] = set()

    def request_stop(self, run_id: str) -> None:
        self._canceled.add(run_id)

    def run(
        self,
        trip_id: str,
        input_version_id: str,
        confirmed: ConfirmedInput,
        now: datetime | None = None,
        run_id: str | None = None,
        preferences: list[str] | None = None,
    ) -> tuple[Run, Draft | None]:
        run_id = run_id or str(uuid.uuid4())
        run = Run(
            run_id=run_id,
            trip_id=trip_id,
            input_version_id=input_version_id,
            status="Running",
        )
        try:
            options = self._load(run_id, run, confirmed)
            outcome: PlanOutcome = self.planner.plan(
                confirmed, options, now=now, preferences=preferences,
            )
            run.external_calls_count += 1
            run.repair_attempts = outcome.repair_attempts

            if run_id in self._canceled:
                run.status = "Canceled"
            elif outcome.draft.validation.status == "Valid against evidence":
                run.status = "Completed"
            else:
                run.status = "Needs attention"
                run.failure_reason = (
                    "; ".join(outcome.draft.validation.reasons)
                    or outcome.draft.validation.status
                )
            return run, outcome.draft
        except RunEnvelopeExceeded as exc:
            run.status = "Canceled" if run_id in self._canceled else "Needs attention"
            run.failure_reason = str(exc)
            return run, None
        except Exception as exc:  # 兜底：不静默吞异常，标记 Failed
            run.status = "Failed"
            run.failure_reason = str(exc)
            return run, None
        finally:
            self._canceled.discard(run_id)

    def _load(self, run_id: str, run: Run, confirmed: ConfirmedInput) -> DemoOptions:
        if run_id in self._canceled:
            run.status = "Canceled"
            raise RunEnvelopeExceeded("Run stopped.")
        self._check_envelope(run)
        if self.load_options is None:
            raise RuntimeError("No load_options adapter was injected.")
        return self.load_options(
            confirmed.origin,
            confirmed.destination,
            confirmed.start_date,
            confirmed.end_date,
            confirmed.timezone,
        )

    def _check_envelope(self, run: Run) -> None:
        if run.external_calls_count >= settings.max_external_calls_per_run:
            raise RunEnvelopeExceeded("External call limit exceeded.")
