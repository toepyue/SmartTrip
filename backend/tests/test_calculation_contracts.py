"""计算契约测试（P1 的"完成定义"）。

⚠️ 下方业务用例以 @pytest.mark.skip 占位。P1 实现 calculation 模块后，
逐个取消 skip；全部变绿即里程碑 1 完成。断言数值来自 SRS AT-04/AT-05。
"""
from __future__ import annotations

import pytest

from app.calculation.schemas import (
    BudgetLine,
    CalculateBudgetRequest,
    FxRate,
)

FX = {
    "CNY": FxRate(rate="1.0", evidence_id="FX-BASE", observed_at="2026-11-16T00:00:00Z"),
    "JPY": FxRate(rate="0.048", evidence_id="FX-01", observed_at="2026-11-16T00:00:00Z"),
}


def _demo_budget_request() -> CalculateBudgetRequest:
    """AT-04/AT-05 的预算输入：1800+1800+300+600+300 = 4800，余量 200。"""
    return CalculateBudgetRequest(
        base_currency="CNY",
        confirmed_budget="5000.00",
        lines=[
            BudgetLine(item_id="t", category="transport", quantity=1, unit_price="1800.00", currency="CNY", evidence_id="T-12"),
            BudgetLine(item_id="h", category="lodging", quantity=1, unit_price="1800.00", currency="CNY", evidence_id="H-07"),
            BudgetLine(item_id="l", category="local", quantity=1, unit_price="300.00", currency="CNY", evidence_id="R-09"),
            BudgetLine(item_id="m", category="meals", quantity=1, unit_price="600.00", currency="CNY", evidence_id="MEALS"),
            BudgetLine(item_id="c", category="contingency", quantity=1, unit_price="300.00", currency="CNY", evidence_id="CONT"),
        ],
        fx_rates=FX,
    )


def test_schema_accepts_demo_budget() -> None:
    """契约自检：demo 输入能通过 schema 校验。"""
    req = _demo_budget_request()
    assert req.confirmed_budget == "5000.00"
    assert len(req.lines) == 5


@pytest.mark.skip(reason="P1 实现 calculate_budget 后取消 skip")
def test_at05_budget_4800_headroom_200() -> None:
    from app.calculation.budget import calculate_budget

    resp = calculate_budget(_demo_budget_request())
    assert resp.status == "pass"
    assert resp.grand_total == "4800.00"
    assert resp.headroom == "200.00"
    assert resp.category_totals["transport"] == "1800.00"
    assert resp.category_totals["lodging"] == "1800.00"


@pytest.mark.skip(reason="P1 实现 calculate_budget 后取消 skip")
def test_missing_fx_returns_unknown() -> None:
    """BR-01：缺汇率返回 UNKNOWN_FX(unknown)，绝不为 0。"""
    from app.calculation.budget import calculate_budget

    req = _demo_budget_request()
    req.fx_rates.pop("CNY")  # 缺少基础币种汇率
    resp = calculate_budget(req)
    assert resp.status == "unknown"
    assert resp.error_code == "UNKNOWN_FX"


@pytest.mark.skip(reason="P1 实现 check_schedule 后取消 skip")
def test_at05_transfer_buffer_fails() -> None:
    """AT-05：09:40 抵达 + 45m 换乘 + 15m 缓冲无法赶上 10:00 会议 -> fail。"""
    from app.calculation.schedule import check_schedule
    from app.calculation.schemas import CheckScheduleRequest, RouteEvidence, TimedItem

    req = CheckScheduleRequest(
        start_date="2026-11-17",
        end_date="2026-11-17",
        timezone="Asia/Tokyo",
        items=[
            TimedItem(item_id="arrival", start_utc="2026-11-17T00:40:00Z", end_utc="2026-11-17T00:40:00Z", tz="Asia/Tokyo"),
            TimedItem(item_id="meeting", start_utc="2026-11-17T01:00:00Z", end_utc="2026-11-17T02:00:00Z", tz="Asia/Tokyo", locked=True),
        ],
        routes=[RouteEvidence(from_item_id="arrival", to_item_id="meeting", duration_min=45, evidence_id="R-T99")],
        buffer_min=15,
    )
    resp = check_schedule(req)
    assert resp.status == "fail"


@pytest.mark.skip(reason="P1 实现 validate_itinerary 后取消 skip")
def test_same_input_same_hash() -> None:
    """AT-05：相同输入重复校验产出完全一致的 input_hash。"""
    from app.calculation.validator import validate_itinerary
    from app.calculation.schemas import CheckScheduleRequest, ValidateItineraryRequest

    budget = _demo_budget_request()
    schedule = CheckScheduleRequest(start_date="2026-11-16", end_date="2026-11-18", timezone="Asia/Tokyo", items=[])
    r1 = validate_itinerary(ValidateItineraryRequest(budget=budget, schedule=schedule, evidence=[]))
    r2 = validate_itinerary(ValidateItineraryRequest(budget=budget, schedule=schedule, evidence=[]))
    assert r1.input_hash == r2.input_hash
