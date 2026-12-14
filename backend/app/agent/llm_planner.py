"""可选 LLM 规划器（P1 负责，M4）。

仅在 ``model_consent=True`` 且注入 ``ModelClient`` 时启用；发送前经
``services.privacy`` 脱敏。LLM 只给出**非权威建议**（一条偏好字符串），
预算汇总、时间冲突与可行性仍由 Calculation API 判定，严禁 LLM 越权。
任何失败（未配置 / 未授权 / 客户端异常）都无缝降级到确定性规划器。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from app.agent.deterministic_planner import DeterministicPlanner, PlanOutcome
from app.agent.state import DemoOptions
from app.services.privacy import may_send_to_model


@dataclass
class ModelSuggestion:
    """LLM 的非权威建议：一条偏好字符串（映射到确定性规划器）+ 本次成本。"""

    preference: str | None = None
    cost_usd: str = "0.00"


class ModelClient(Protocol):
    """LLM 客户端协议：根据脱敏 payload 与候选返回一条非权威建议。"""

    def suggest(self, payload: dict, options: DemoOptions) -> ModelSuggestion:
        ...


class MockModelClient:
    """Mock-First LLM 客户端：确定性返回建议并上报受控成本，供演示与测试。"""

    def __init__(self, preference: str | None = "shorter commute", cost_usd: str = "0.01"):
        self.preference = preference
        self.cost_usd = cost_usd

    def suggest(self, payload: dict, options: DemoOptions) -> ModelSuggestion:
        # 真实实现会把 payload/options 发给模型；这里用受控夹具确定返回。
        return ModelSuggestion(preference=self.preference, cost_usd=self.cost_usd)


class LlmPlanner:
    """有界 LLM 规划器：授权且可用时给建议，否则回退确定性规划。"""

    def __init__(
        self,
        client: ModelClient | None = None,
        deterministic: DeterministicPlanner | None = None,
    ):
        self.client = client
        self.deterministic = deterministic or DeterministicPlanner()

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def plan(
        self,
        confirmed: Any,
        options: DemoOptions,
        now=None,
        preferences: list[str] | None = None,
        model_consent: bool = False,
    ) -> PlanOutcome:
        # 未授权或未配置模型 -> 确定性降级（CLAUDE.md 确定性演示路径）。
        ok, payload = may_send_to_model(self.enabled and model_consent, confirmed)
        if not ok:
            return self.deterministic.plan(confirmed, options, now=now, preferences=preferences)

        try:
            suggestion = self.client.suggest(payload, options)
        except Exception:
            return self.deterministic.plan(confirmed, options, now=now, preferences=preferences)

        effective = list(preferences or [])
        if suggestion.preference and suggestion.preference not in effective:
            effective.append(suggestion.preference)

        # 最终候选选择、组装与校验仍走确定性规划器；LLM 只是建议偏好。
        outcome = self.deterministic.plan(confirmed, options, now=now, preferences=effective)
        outcome.model_calls = 1
        outcome.cost_usd = suggestion.cost_usd
        return outcome


__all__ = ["ModelSuggestion", "ModelClient", "MockModelClient", "LlmPlanner"]
