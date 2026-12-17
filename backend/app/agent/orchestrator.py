"""AgentOrchestrator（P1 负责）。

串起 理解 -> 规划 -> 执行(适配器) -> 观察 -> 校验(计算API) -> 提议 的循环，
在每个动作前校验 RunEnvelope 限额，支持 Stop 中止（UC-12）。

MVP 首轮为确定性路径：一次 load_demo_options（1 次外部调用）+ 一次 plan + 校验。
M4 起默认规划器为 LlmPlanner（内部包装确定性规划器）：仅在 model_consent 且注入
ModelClient 时发起一次非权威建议，其余情况无缝降级到确定性规划器。

RunEnvelope（NFR-A3）在此统一强制：
  - 外部/适配器调用 <= 12（settings.max_external_calls_per_run）
  - 模型调用 <= 4（settings.max_model_calls_per_run）
  - 修复尝试 <= 2（settings.max_repair_attempts，由规划器内部强制）
  - 硬超时 90 秒（settings.run_timeout_seconds）
  - 单次运行成本 <= USD 0.10（settings.max_run_cost_usd）
"""
from __future__ import annotations

import inspect
import time
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Callable

from app.agent.deterministic_planner import DeterministicPlanner, PlanOutcome
from app.agent.llm_planner import LlmPlanner, ModelClient
from app.agent.state import ConfirmedInput, DemoOptions, Draft, Run
from app.config import settings


class RunEnvelopeExceeded(Exception):
    """运行边界被触发（调用次数超限 / 超时 / 成本超限 / 已停止）。"""


class AgentOrchestrator:
    def __init__(
        self,
        planner: DeterministicPlanner | LlmPlanner | None = None,
        load_options: Callable[..., DemoOptions] | None = None,
        llm_client: ModelClient | None = None,
        allow_route_network: bool = False,
    ):
        self.planner = planner or LlmPlanner(
            client=llm_client, allow_route_network=allow_route_network
        )
        self.load_options = load_options
        self._canceled: set[str] = set()
        self._deadline: float | None = None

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
        model_consent: bool = False,
        deadline: float | None = None,
    ) -> tuple[Run, Draft | None]:
        run_id = run_id or str(uuid.uuid4())
        self._deadline = (
            deadline if deadline is not None
            else time.monotonic() + settings.run_timeout_seconds
        )
        run = Run(
            run_id=run_id,
            trip_id=trip_id,
            input_version_id=input_version_id,
            status="Running",
        )
        try:
            options = self._load(run_id, run, confirmed)
            self._check_envelope(run)  # 规划（可能含 1 次 LLM 调用）前再校验一次
            outcome: PlanOutcome = self.planner.plan(
                confirmed, options, now=now, preferences=preferences,
                model_consent=model_consent,
            )
            run.external_calls_count += 1
            run.repair_attempts = outcome.repair_attempts
            run.model_calls_count += outcome.model_calls
            run.estimated_cost_usd = format(
                Decimal(run.estimated_cost_usd) + Decimal(outcome.cost_usd), ".2f",
            )
            self._check_envelope(run)  # 事后核对成本/调用是否越界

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
            self._deadline = None

    def _load(self, run_id: str, run: Run, confirmed: ConfirmedInput) -> DemoOptions:
        if run_id in self._canceled:
            run.status = "Canceled"
            raise RunEnvelopeExceeded("Run stopped.")
        self._check_envelope(run)
        if self.load_options is None:
            raise RuntimeError("No load_options adapter was injected.")
        sig = inspect.signature(self.load_options)
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        kwargs: dict = {}
        if has_var_kw or "base_currency" in sig.parameters:
            kwargs["base_currency"] = confirmed.currency
        if has_var_kw or "fixed_events" in sig.parameters:
            kwargs["fixed_events"] = confirmed.fixed_events
        if has_var_kw or "max_candidates" in sig.parameters:
            kwargs["max_candidates"] = 10
        return self.load_options(
            confirmed.origin,
            confirmed.destination,
            confirmed.start_date,
            confirmed.end_date,
            confirmed.timezone,
            **kwargs,
        )

    def _check_envelope(self, run: Run) -> None:
        if run.external_calls_count >= settings.max_external_calls_per_run:
            raise RunEnvelopeExceeded("External call limit exceeded.")
        if run.model_calls_count >= settings.max_model_calls_per_run:
            raise RunEnvelopeExceeded("Model call limit exceeded.")
        if self._deadline is not None and time.monotonic() > self._deadline:
            raise RunEnvelopeExceeded("Run timed out.")
        if Decimal(run.estimated_cost_usd) >= Decimal(settings.max_run_cost_usd):
            raise RunEnvelopeExceeded("Run cost limit exceeded.")
