"""确定性规划器 + 编排器测试（P1，M2）。

用东京夹具的固定候选构造 DemoOptions，断言：
  - 预算 4800.00 / 余量 200.00（docs/09 映射表）
  - 日程覆盖两晚住宿 + 固定会议，validate 结果为 Valid against evidence
  - 编排器返回 Completed，外部调用计数与修复次数正确
"""
from __future__ import annotations

import pytest

from app.agent.deterministic_planner import DeterministicPlanner
from app.agent.orchestrator import AgentOrchestrator
from app.agent.state import (
    BudgetDefaults,
    ConfirmedInput,
    DemoOptions,
    FixedEvent,
    Fx,
    Lodging,
    Route,
    Transport,
    demo_now,
)

BASELINE = "2026-11-16T00:00:00Z"


def _demo_options() -> DemoOptions:
    return DemoOptions(
        transport=[
            Transport(source_id="T-12", observed_at=BASELINE, expires_at="2026-11-16T00:30:00Z", mode="MOCK",
                      price="1800.00", currency="CNY", depart_utc="2026-11-16T04:30:00Z", arrive_utc="2026-11-16T07:30:00Z"),
            Transport(source_id="T-15", observed_at=BASELINE, expires_at="2026-11-16T00:30:00Z", mode="MOCK",
                      price="2200.00", currency="CNY", depart_utc=None, arrive_utc=None),
            Transport(source_id="T-99", observed_at=BASELINE, expires_at="2026-11-16T00:30:00Z", mode="MOCK",
                      price="1800.00", currency="CNY", depart_utc="2026-11-17T00:40:00Z", arrive_utc="2026-11-17T00:40:00Z"),
        ],
        lodging=[
            Lodging(source_id="H-07", observed_at=BASELINE, expires_at="2026-11-16T00:30:00Z", mode="MOCK",
                    price_per_night="900.00", nights=2, total="1800.00", currency="CNY",
                    commute_to_office_min=45, local_transport_total="300.00"),
            Lodging(source_id="H-09", observed_at=BASELINE, expires_at="2026-11-16T00:30:00Z", mode="MOCK",
                    price_per_night="975.00", nights=2, total="1950.00", currency="CNY",
                    commute_to_office_min=20, local_transport_total="200.00"),
        ],
        routes=[
            Route(source_id="R-04", observed_at=BASELINE, expires_at="2026-11-16T01:00:00Z", mode="MOCK",
                  from_="Airport", to="H-07", duration_min=60),
            Route(source_id="R-09", observed_at=BASELINE, expires_at="2026-11-16T01:00:00Z", mode="MOCK",
                  from_="H-07", to="Tokyo office", duration_min=45),
            Route(source_id="R-08", observed_at=BASELINE, expires_at="2026-11-16T01:00:00Z", mode="MOCK",
                  from_="H-09", to="Tokyo office", duration_min=20),
            Route(source_id="R-T99", observed_at=BASELINE, expires_at="2026-11-16T01:00:00Z", mode="MOCK",
                  from_="Airport", to="Tokyo office", duration_min=45),
        ],
        fx_rates=[
            Fx(source_id="FX-01", observed_at=BASELINE, expires_at="2026-11-17T00:00:00Z", mode="MOCK",
               from_="CNY", to="CNY", rate="1.0"),
            Fx(source_id="FX-01", observed_at=BASELINE, expires_at="2026-11-17T00:00:00Z", mode="MOCK",
               from_="JPY", to="CNY", rate="0.048"),
        ],
        budget_defaults=BudgetDefaults(
            meals={"amount": "600.00", "currency": "CNY"},
            contingency={"amount": "300.00", "currency": "CNY"},
        ),
    )


def _confirmed_input() -> ConfirmedInput:
    return ConfirmedInput(
        trip_id="00000000-0000-4000-8000-000000000010",
        input_version_id="00000000-0000-4000-8000-000000000020",
        version_num=1,
        status="confirmed",
        origin="Shanghai",
        destination="Tokyo",
        start_date="2026-11-16",
        end_date="2026-11-18",
        timezone="Asia/Tokyo",
        budget_amount="5000.00",
        currency="CNY",
        fixed_events=[
            FixedEvent(id="E-01", title="Meeting", start_utc="2026-11-17T01:00:00Z",
                       end_utc="2026-11-17T02:00:00Z", tz="Asia/Tokyo",
                       location="Tokyo office", locked=True),
        ],
        preferences=["public transit"],
    )


def test_planner_produces_valid_baseline() -> None:
    outcome = DeterministicPlanner().plan(_confirmed_input(), _demo_options(), now=demo_now())
    draft = outcome.draft

    assert outcome.repair_attempts == 0
    assert draft.validation.status == "Valid against evidence"
    assert draft.validation.budget is not None
    assert draft.validation.budget.grand_total == "4800.00"
    assert draft.validation.budget.headroom == "200.00"
    assert draft.validation.budget.category_totals["transport"] == "1800.00"
    assert draft.validation.budget.category_totals["lodging"] == "1800.00"

    # 日程覆盖两晚住宿，抵达条目 + 固定会议按时间排序
    schedule = draft.validation.schedule
    assert schedule is not None and schedule.status == "pass"
    assert [i.item_id for i in draft.items] == ["arrival", "E-01"]
    assert draft.items[0].title == "Arrival in Tokyo"
    assert draft.items[0].evidence_ids == ["T-12", "R-T99"]
    assert draft.items[1].title == "Meeting at Tokyo office"
    assert draft.items[1].locked is True
    assert draft.validation.assumptions == ["Meals and contingency are estimates."]


def test_planner_selects_cheapest_transport_and_lodging() -> None:
    draft = DeterministicPlanner().plan(_confirmed_input(), _demo_options(), now=demo_now()).draft
    # 交通 T-12（1800）与住宿 H-07（1800）为最便宜组合
    evidence_ids = {s.source_id for s in draft.evidence}
    assert "T-12" in evidence_ids and "H-07" in evidence_ids


def test_planner_finds_arrival_route_when_location_is_city_name() -> None:
    # 用户只填城市名 "Tokyo" 时，仍应匹配机场→办公地点的路线 R-T99，不报 Missing route time。
    confirmed = _confirmed_input().model_copy(
        update={"fixed_events": [
            FixedEvent(id="E-01", title="Meeting", start_utc="2026-11-17T01:00:00Z",
                       end_utc="2026-11-17T02:00:00Z", tz="Asia/Tokyo",
                       location="Tokyo", locked=True),
        ]}
    )
    draft = DeterministicPlanner().plan(confirmed, _demo_options(), now=demo_now()).draft
    assert draft.validation.status == "Valid against evidence"
    assert draft.validation.budget.grand_total == "4800.00"
    assert draft.items[0].evidence_ids == ["T-12", "R-T99"]


def test_planner_prefers_shorter_commute_on_replan() -> None:
    # UC-07：偏好“最短通勤”从 H-07（45 分钟）切换到 H-09（20 分钟），净增 +50。
    draft = DeterministicPlanner().plan(
        _confirmed_input(), _demo_options(), now=demo_now(), preferences=["shorter commute"],
    ).draft
    assert draft.validation.status == "Valid against evidence"
    assert draft.validation.budget.category_totals["lodging"] == "1950.00"
    assert draft.validation.budget.category_totals["local"] == "200.00"
    assert draft.validation.budget.grand_total == "4850.00"
    assert draft.validation.budget.headroom == "150.00"
    assert {s.source_id for s in draft.evidence} >= {"H-09", "R-08"}


def test_orchestrator_completes_with_envelope_counts() -> None:
    orch = AgentOrchestrator(
        planner=DeterministicPlanner(),
        load_options=lambda *a, **k: _demo_options(),
    )
    run, draft = orch.run(
        trip_id="00000000-0000-4000-8000-000000000010",
        input_version_id="00000000-0000-4000-8000-000000000020",
        confirmed=_confirmed_input(),
        now=demo_now(),
    )

    assert run.status == "Completed"
    assert run.external_calls_count == 1
    assert run.model_calls_count == 0
    assert run.repair_attempts == 0
    assert run.estimated_cost_usd == "0.00"
    assert draft is not None and draft.validation.status == "Valid against evidence"


def test_orchestrator_without_load_options_fails_cleanly() -> None:
    orch = AgentOrchestrator(planner=DeterministicPlanner(), load_options=None)
    run, draft = orch.run(
        trip_id="t", input_version_id="i", confirmed=_confirmed_input(), now=demo_now()
    )
    assert run.status == "Failed"
    assert run.failure_reason is not None
    assert draft is None


def test_budget_null_unit_price_returns_missing_price() -> None:
    from app.calculation.budget import calculate_budget
    from app.calculation.schemas import BudgetLine, CalculateBudgetRequest, FxRate

    req = CalculateBudgetRequest(
        base_currency="CNY",
        confirmed_budget="5000.00",
        lines=[BudgetLine(item_id="t", category="transport", quantity=1, unit_price=None, currency="CNY", evidence_id="T-12")],
        fx_rates={"CNY": FxRate(rate="1.0", evidence_id="FX-BASE", observed_at=BASELINE)},
    )
    resp = calculate_budget(req)
    assert resp.status == "unknown"
    assert resp.error_code == "MISSING_PRICE"
