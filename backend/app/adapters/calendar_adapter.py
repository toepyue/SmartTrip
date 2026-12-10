"""日历忙闲适配器（P1 唐独彪 负责）。

返回授权范围内的忙碌时段（来自 ``calendar_busy`` 夹具）。
未授权或撤销授权时返回空数组，不影响手动录入的固定日程。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.adapters.base import AdapterError, load_fixture, parse_utc


def read_calendar(
    start_date: str,
    end_date: str,
    timezone: str,
    consented: bool = True,
) -> list[dict]:
    """返回行程当地日期范围内的 MOCK 忙碌块。"""
    if not consented:
        return []
    try:
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise AdapterError(f"Invalid calendar range or timezone: {exc}") from exc

    slots: list[dict] = []
    for slot in load_fixture().get("calendar_busy", []):
        start_utc = parse_utc(slot["start_utc"])
        end_utc = parse_utc(slot["end_utc"])
        local_start = start_utc.astimezone(zone).date()
        # 与行程接口的预览规则一致：结束前 1 微秒用于判断最后一夜。
        local_end = (end_utc - timedelta(microseconds=1)).astimezone(zone).date()
        if start <= local_start and local_end <= end:
            slots.append({**slot, "mode": "MOCK"})
    return slots
