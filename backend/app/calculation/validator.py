"""validate_itinerary 实现（P1 负责）。

组合 calculate_budget + check_schedule + 证据新鲜度（BR-05，基于受控时钟：
交通/住宿 <=30min，路线/天气 <=60min，汇率 <=24h），映射总体状态：
  任一强制规则 fail      -> "Invalid"
  否则任一强制规则 unknown -> "Needs attention"
  全部强制规则 pass       -> "Valid against evidence"
并返回规范化输入的 SHA-256 作为 input_hash（可复现性，AT-05）。

受控时钟通过 `now` 参数注入（缺省为当前 UTC），保证测试确定性。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from app.calculation.budget import calculate_budget
from app.calculation.schedule import check_schedule
from app.calculation.schemas import ValidateItineraryRequest, ValidateItineraryResponse
from app.config import settings

# BR-05 证据过期策略（分钟）。calendar 无 TTL，跳过新鲜度校验。
EVIDENCE_TTL_MINUTES: dict[str, int | None] = {
    "transport": settings.ttl_transport_minutes,
    "lodging": settings.ttl_lodging_minutes,
    "route": settings.ttl_route_minutes,
    "weather": settings.ttl_weather_minutes,
    "fx": settings.ttl_fx_hours * 60,
    "calendar": None,
}


def _parse_utc(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _canonical_json(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def validate_itinerary(
    request: ValidateItineraryRequest,
    now: datetime | None = None,
) -> ValidateItineraryResponse:
    budget = calculate_budget(request.budget)
    schedule = check_schedule(request.schedule)

    if now is None:
        now = datetime.now(timezone.utc)

    reasons: list[str] = []

    # 证据新鲜度（BR-05）
    evidence_unknown = False
    for ev in request.evidence:
        ttl_min = EVIDENCE_TTL_MINUTES.get(ev.category)
        if ttl_min is None:
            continue  # 无 TTL 的类别（如 calendar）不参与新鲜度校验
        observed = _parse_utc(ev.observed_at)
        if observed is None:
            evidence_unknown = True
            reasons.append(f"证据 {ev.evidence_id} 观测时间非法")
            continue
        if now < observed:
            evidence_unknown = True
            reasons.append(f"证据 {ev.evidence_id} 观测时间晚于当前时间")
            continue
        if now - observed > timedelta(minutes=ttl_min):
            evidence_unknown = True
            reasons.append(f"证据 {ev.evidence_id} 已过期（{ev.category} TTL {ttl_min} 分钟）")

    # 汇总 budget/schedule 的可读原因
    if budget.error_code:
        reasons.append(f"预算：{budget.error_code}")
    if schedule.error_code:
        reasons.append(f"日程：{schedule.error_code}")
    for rr in schedule.rule_results:
        if rr.status != "pass" and rr.message:
            reasons.append(rr.message)

    # 总状态映射
    has_fail = budget.status == "fail" or schedule.status == "fail"
    has_unknown = (
        budget.status == "unknown" or schedule.status == "unknown" or evidence_unknown
    )

    if has_fail:
        status = "Invalid"
    elif has_unknown:
        status = "Needs attention"
    else:
        status = "Valid against evidence"

    input_hash = hashlib.sha256(
        _canonical_json(request.model_dump(mode="json")).encode("utf-8")
    ).hexdigest()

    return ValidateItineraryResponse(
        status=status,
        reasons=reasons,
        assumptions=[],
        input_hash=input_hash,
        budget=budget,
        schedule=schedule,
    )
