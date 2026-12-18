"""check_schedule 实现（P1 负责）。

业务规则 BR-02/03/04：
  UTC 瞬时存储 + IANA 展示；拒绝歧义/不存在的本地时间、重叠、越界条目；
  next.start_utc >= prev.end_utc + route_duration_min + buffer_min；
  酒店须覆盖每个必需过夜日期。
  缺路线耗时 -> INCOMPLETE_EVIDENCE(unknown)；非法本地时间 -> INVALID_TIME。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.calculation.schemas import (
    CheckScheduleRequest,
    CheckScheduleResponse,
    RuleResult,
)


def _parse_utc(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        return None  # 输入必须为带时区的 UTC 瞬时
    return dt.astimezone(timezone.utc)


def _parse_naive_date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def check_schedule(request: CheckScheduleRequest) -> CheckScheduleResponse:
    rule_results: list[RuleResult] = []

    def _invalid_time(message: str, item_id: str | None = None) -> CheckScheduleResponse:
        affected = [item_id] if item_id else []
        return CheckScheduleResponse(
            status="unknown",
            error_code="INVALID_TIME",
            rule_results=[
                RuleResult(
                    rule_id="BR-02.time", status="unknown",
                    affected_item_ids=affected, message=message,
                )
            ],
        )

    # 行程时区与起止边界
    try:
        trip_tz = ZoneInfo(request.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return _invalid_time(f"Invalid timezone {request.timezone}.")
    trip_start = _parse_naive_date(request.start_date)
    trip_end = _parse_naive_date(request.end_date)
    if trip_start is None or trip_end is None or trip_end < trip_start:
        return _invalid_time("Invalid trip dates.")

    # 1) 解析每个条目的 UTC 时间与时区（BR-02）
    parsed: dict[str, tuple[datetime, datetime]] = {}
    for item in request.items:
        try:
            ZoneInfo(item.tz)
        except (ZoneInfoNotFoundError, ValueError):
            return _invalid_time("Invalid item timezone.", item.item_id)
        start = _parse_utc(item.start_utc)
        end = _parse_utc(item.end_utc)
        if start is None or end is None:
            return _invalid_time("Invalid item time.", item.item_id)
        if end < start:
            return _invalid_time("End time precedes start time.", item.item_id)
        parsed[item.item_id] = (start, end)

    # 2) 越界校验（BR-02.boundary）：仅在失败时列出，避免报告被通过项淹没。
    for item in request.items:
        start, end = parsed[item.item_id]
        local_start = start.astimezone(trip_tz).date()
        local_end = end.astimezone(trip_tz).date()
        if local_start < trip_start or local_end > trip_end:
            rule_results.append(
                RuleResult(
                    rule_id="BR-02.boundary", status="fail",
                    affected_item_ids=[item.item_id], message="Item is outside the trip dates.",
                )
            )

    # 3) 时间重叠（BR-02.overlap）
    for i in range(len(request.items)):
        for j in range(i + 1, len(request.items)):
            a, b = request.items[i], request.items[j]
            s1, e1 = parsed[a.item_id]
            s2, e2 = parsed[b.item_id]
            if s1 < e2 and s2 < e1:
                rule_results.append(
                    RuleResult(
                        rule_id="BR-02.overlap", status="fail",
                        affected_item_ids=[a.item_id, b.item_id], message="Items overlap.",
                    )
                )

    # 4) 换乘缓冲（BR-03.transfer）
    routes_map = {(r.from_item_id, r.to_item_id): r.duration_min for r in request.routes}
    ordered = sorted(request.items, key=lambda it: parsed[it.item_id][0])
    incomplete_evidence = False
    if len(ordered) >= 2:
        for prev, nxt in zip(ordered, ordered[1:]):
            duration = routes_map.get((prev.item_id, nxt.item_id))
            if duration is None:
                incomplete_evidence = True
                rule_results.append(
                    RuleResult(
                        rule_id="BR-03.transfer", status="unknown",
                        affected_item_ids=[prev.item_id, nxt.item_id], message="Missing route time.",
                    )
                )
                continue
            required_start = parsed[prev.item_id][1] + timedelta(
                minutes=duration + request.buffer_min
            )
            if parsed[nxt.item_id][0] < required_start:
                item_tz = ZoneInfo(nxt.tz)
                earliest = required_start.astimezone(item_tz).strftime("%H:%M")
                scheduled = parsed[nxt.item_id][0].astimezone(item_tz).strftime("%H:%M")
                message = (
                    f"Earliest arrival is {earliest}; the locked meeting starts at {scheduled}."
                    if nxt.locked
                    else f"Earliest arrival is {earliest}; the next item starts at {scheduled}."
                )
                rule_results.append(
                    RuleResult(
                        rule_id="BR-03.transfer", status="fail",
                        affected_item_ids=[prev.item_id, nxt.item_id], message=message,
                    )
                )
            else:
                rule_results.append(
                    RuleResult(
                        rule_id="BR-03.transfer", status="pass",
                        affected_item_ids=[prev.item_id, nxt.item_id],
                    )
                )

    # 5) 过夜住宿覆盖（BR-04.overnight）
    if request.required_overnight_dates:
        covered = {s.date for s in request.lodging_stays}
        missing = sorted(d for d in request.required_overnight_dates if d not in covered)
        if missing:
            rule_results.append(
                RuleResult(
                    rule_id="BR-04.overnight", status="fail",
                    message=f"Missing lodging for {', '.join(missing)}.",
                )
            )
        else:
            rule_results.append(RuleResult(rule_id="BR-04.overnight", status="pass"))

    elif request.consecutive_lodging_nights is not None and trip_end > trip_start:
        nights = (trip_end - trip_start).days
        quoted = request.consecutive_lodging_nights
        rule_results.append(RuleResult(
            rule_id="BR-04.overnight",
            status="pass" if quoted >= nights else "fail",
            message=None if quoted >= nights else f"Hotel quote covers {quoted} of {nights} required nights.",
        ))

    # 汇总状态与错误码
    if any(rr.status == "fail" for rr in rule_results):
        status = "fail"
    elif any(rr.status == "unknown" for rr in rule_results):
        status = "unknown"
    else:
        status = "pass"

    error_code = "INCOMPLETE_EVIDENCE" if incomplete_evidence else None

    return CheckScheduleResponse(status=status, error_code=error_code, rule_results=rule_results)
