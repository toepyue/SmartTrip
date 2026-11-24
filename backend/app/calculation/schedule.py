"""check_schedule 实现（P1 负责）。

业务规则 BR-02/03/04：
  UTC 瞬时存储 + IANA 展示；拒绝歧义/不存在的本地时间、重叠、越界条目；
  next.start_utc >= prev.end_utc + route_duration_min + buffer_min；
  酒店须覆盖每个必需过夜日期。
  缺路线耗时 -> INCOMPLETE_EVIDENCE(unknown)；非法本地时间 -> INVALID_TIME。
"""
from __future__ import annotations

from app.calculation.schemas import CheckScheduleRequest, CheckScheduleResponse


def check_schedule(request: CheckScheduleRequest) -> CheckScheduleResponse:
    """P1 待实现：见 docs/03-data-and-api-contracts.md 第 3.2 节与测试 test_calculation_contracts.py。"""
    raise NotImplementedError("check_schedule 待 P1 实现")
