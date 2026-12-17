"""可选 LLM 规划器（P1 负责，M4 + Phase 4 DeepSeek 接入）。

仅在 ``model_consent=True`` 且注入 ``ModelClient`` 时启用；发送前经
``services.privacy`` 脱敏。LLM 只给出**非权威建议**（候选 ID 偏好 / 偏好标签 / 理由），
所有 ID 均须通过真实候选白名单校验；预算汇总、时间冲突与可行性仍由 Calculation API
权威判定，严禁 LLM 越权或编造选项。任何失败（未配置 / 未授权 / 客户端异常）都无缝
降级到确定性规划器。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

from app.agent.deterministic_planner import DeterministicPlanner, PlanOutcome
from app.agent.state import DemoOptions
from app.services.deepseek_client import DeepSeekClient, LlmClientError
from app.services.privacy import may_send_to_model

logger = logging.getLogger(__name__)

_PLAN_SYSTEM_PROMPT = """You are a non-authoritative travel option advisor.
You receive redacted trip constraints (dates, budget, currency, locked event time windows, user preferences)
and a list of real transport and lodging candidates.
Choose the single best transport source_id and lodging source_id from the provided lists that best fit
the locked event times, budget, and user preferences.

Return ONLY a JSON object:
{
  "transport_source_id": string | null,
  "lodging_source_id": string | null,
  "preference": string | null,
  "rationale": string | null
}

Strict rules:
- ONLY pick source_id values that appear verbatim in the provided lists. Never invent IDs or prices.
- Never assume locked meetings can be moved; prefer flights arriving well before the earliest locked event.
- Keep rationale to one short English sentence (max 25 words)."""


@dataclass
class ModelSuggestion:
    """LLM 的非权威建议：偏好标签 / 候选 ID 推荐 / 简短理由 + 本次成本。"""

    preference: str | None = None
    transport_source_id: str | None = None
    lodging_source_id: str | None = None
    rationale: str | None = None
    cost_usd: str = "0.00"


class ModelClient(Protocol):
    """LLM 客户端协议：根据脱敏 payload 与候选返回非权威建议。"""

    def suggest(self, payload: dict, options: DemoOptions) -> ModelSuggestion:
        ...


class MockModelClient:
    """Mock-First LLM 客户端：确定性返回建议并上报受控成本，供演示与测试。"""

    def __init__(
        self,
        preference: str | None = "shorter commute",
        cost_usd: str = "0.01",
        transport_source_id: str | None = None,
        lodging_source_id: str | None = None,
        rationale: str | None = None,
    ):
        self.preference = preference
        self.cost_usd = cost_usd
        self.transport_source_id = transport_source_id
        self.lodging_source_id = lodging_source_id
        self.rationale = rationale

    def suggest(self, payload: dict, options: DemoOptions) -> ModelSuggestion:
        return ModelSuggestion(
            preference=self.preference,
            transport_source_id=self.transport_source_id,
            lodging_source_id=self.lodging_source_id,
            rationale=self.rationale,
            cost_usd=self.cost_usd,
        )


class DeepSeekModelClient:
    """Real DeepSeek-backed advisor client (non-authoritative; strict ID whitelist downstream)."""

    def __init__(self, client: DeepSeekClient | None = None):
        self._owns_client = client is None
        self._client = client or DeepSeekClient()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def suggest(self, payload: dict, options: DemoOptions) -> ModelSuggestion:
        summary = {
            "trip": payload,
            "transports": [
                {
                    "source_id": t.source_id,
                    "price": t.price,
                    "currency": t.currency,
                    "depart_utc": t.depart_utc,
                    "arrive_utc": t.arrive_utc,
                    "airline": t.airline,
                    "stops": t.stops,
                    "duration_minutes": t.duration_minutes,
                    "round_trip": t.return_depart_utc is not None,
                }
                for t in options.transport
            ],
            "lodgings": [
                {
                    "source_id": l.source_id,
                    "name": l.name,
                    "room_type": l.room_type,
                    "total": l.total,
                    "currency": l.currency,
                    "nights": l.nights,
                    "commute_to_office_min": l.commute_to_office_min,
                }
                for l in options.lodging
            ],
        }
        try:
            data, cost_usd = self._client.chat_json(
                _PLAN_SYSTEM_PROMPT,
                json.dumps(summary, ensure_ascii=False),
            )
        except LlmClientError as exc:
            logger.warning("DeepSeek advisor failed: %s", exc)
            raise

        pref = data.get("preference")
        tid = data.get("transport_source_id")
        lid = data.get("lodging_source_id")
        rationale = data.get("rationale")
        return ModelSuggestion(
            preference=str(pref).strip() if isinstance(pref, str) and pref.strip() else None,
            transport_source_id=str(tid).strip() if isinstance(tid, str) and tid.strip() else None,
            lodging_source_id=str(lid).strip() if isinstance(lid, str) and lid.strip() else None,
            rationale=str(rationale).strip() if isinstance(rationale, str) and rationale.strip() else None,
            cost_usd=cost_usd,
        )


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

        effective = list(dict.fromkeys([*confirmed.preferences, *(preferences or [])]))
        if suggestion.preference and suggestion.preference not in effective:
            effective.append(suggestion.preference)

        # 严格白名单校验 LLM 返回的候选 ID，杜绝幻觉 ID 进入规划器。
        valid_t_ids = {t.source_id for t in options.transport}
        valid_l_ids = {l.source_id for l in options.lodging}
        pref_t = suggestion.transport_source_id if suggestion.transport_source_id in valid_t_ids else None
        pref_l = suggestion.lodging_source_id if suggestion.lodging_source_id in valid_l_ids else None
        extra_notes = [f"AI advisor note: {suggestion.rationale}"] if suggestion.rationale else None

        # 最终候选选择、组装与校验仍走确定性规划器 + Calculation API。
        outcome = self.deterministic.plan(
            confirmed,
            options,
            now=now,
            preferences=effective,
            preferred_transport_id=pref_t,
            preferred_lodging_id=pref_l,
            extra_assumptions=extra_notes,
        )
        outcome.model_calls = 1
        outcome.cost_usd = suggestion.cost_usd
        return outcome


__all__ = ["ModelSuggestion", "ModelClient", "MockModelClient", "DeepSeekModelClient", "LlmPlanner"]


import os
from datetime import date
from urllib.request import Request

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.adapters.live_flights import ProviderError, provider_json


class DayIdea(BaseModel):
    day: date
    activity: str = Field(min_length=1, max_length=180)


class FlightChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pair: int
    ideas: list[DayIdea] = Field(max_length=7)


def ask_deepseek(instructions: str, payload: dict) -> str:
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        raise ProviderError("MODEL_NOT_CONFIGURED", "服务器尚未配置 DeepSeek，暂时无法使用智能规划。")
    body = dict(model=os.getenv("DEEPSEEK_MODEL") or "deepseek-flash", stream=False,
                thinking={"type": "disabled"}, max_tokens=650, response_format={"type": "json_object"},
                messages=[{"role": "system", "content": instructions}, {"role": "user", "content":
                    json.dumps(payload, ensure_ascii=False)}])
    result = provider_json(Request("https://api.deepseek.com/chat/completions",
                           data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + key,
                           "Content-Type": "application/json"}), "DeepSeek")
    try:
        response = result["choices"][0]
        if response["finish_reason"] != "stop":
            raise ValueError("Incomplete answer")
        content = response["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("Invalid content")
        return content
    except (IndexError, KeyError, TypeError, ValueError):
        raise ProviderError("INVALID_MODEL_RESPONSE", "DeepSeek 未返回完整结果，请重试。", 502) from None


def choose_flights(city: str, candidates: list[dict]) -> FlightChoice:
    instructions = (
        'Choose a practical pair of flights, balancing fare and stops. Return JSON like '
        '{"pair":0,"ideas":[{"day":"2027-01-15","activity":"Explore Central Park"}]}. '
        'Use an offered pair ID and only its free_days. Give at most one short sightseeing suggestion per day. '
        'Never invent flight details, prices, availability, reservations or opening hours.'
    )
    content = ask_deepseek(instructions, {"city": city, "pairs": candidates})
    try:
        choice = FlightChoice.model_validate_json(content)
        if not 0 <= choice.pair < len(candidates):
            raise ValueError("Unknown pair")
        days = [idea.day.isoformat() for idea in choice.ideas]
        if len(days) != len(set(days)) or not set(days).issubset(candidates[choice.pair]["free_days"]):
            raise ValueError("Suggestion outside stay")
        return choice
    except (IndexError, KeyError, TypeError, ValueError, ValidationError):
        raise ProviderError("INVALID_MODEL_PLAN", "The model returned an unusable itinerary. Please retry.", 502) from None
