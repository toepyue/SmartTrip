"""适配器测试（P1，M2）。

验证：
  - 默认东京夹具与三个共享样例场景都能产出带 MOCK/observed_at/expires_at 的候选；
  - 每类最多 3 项，三例的 source_id 与样例一致；
  - 基础币种对命名为 FX-BASE，原始 FX-01 保留在 payload；
  - 日历适配器遵守授权范围。
"""
from __future__ import annotations

from datetime import datetime

import pytest

from app.adapters.base import demo_clock, load_fixture
from app.adapters.calendar_adapter import read_calendar
from app.adapters.fx_adapter import get_fx_rate
from app.adapters.route_adapter import get_route
from app.adapters.travel_adapter import load_demo_options
from app.config import settings

EXPECTED_SOURCES = {
    "baseline": (["T-12"], ["H-07"], ["R-09", "R-T99"], ["FX-BASE", "FX-01"]),
    "transfer_conflict": (["T-99"], ["H-07"], ["R-09", "R-T99"], ["FX-BASE", "FX-01"]),
    "missing_fx": (["T-12"], ["H-07"], ["R-09", "R-T99"], ["FX-01"]),
}


def _load(monkeypatch, case=None):
    if case is None:
        monkeypatch.delenv("SMARTTRIP_DEMO_CASE", raising=False)
    else:
        monkeypatch.setenv("SMARTTRIP_DEMO_CASE", case)
    return load_demo_options("Shanghai", "Tokyo", "2026-11-16", "2026-11-18", "Asia/Tokyo")


def _lifetime(option) -> int:
    observed = datetime.fromisoformat(option.observed_at.replace("Z", "+00:00"))
    expires = datetime.fromisoformat(option.expires_at.replace("Z", "+00:00"))
    return int((expires - observed).total_seconds() // 60)


@pytest.mark.parametrize("case", list(EXPECTED_SOURCES))
def test_case_options_match_shared_sources(monkeypatch, tokyo_examples, case):
    options = _load(monkeypatch, case)
    transport, lodging, routes, fx = EXPECTED_SOURCES[case]
    assert [item.source_id for item in options.transport] == transport
    assert [item.source_id for item in options.lodging] == lodging
    assert [item.source_id for item in options.routes] == routes
    assert [item.source_id for item in options.fx_rates] == fx
    assert options.budget_defaults.model_dump() == tokyo_examples["cases"][case]["options"]["budget_defaults"]
    assert demo_clock().isoformat().replace("+00:00", "Z") == tokyo_examples["clock_utc"]

    for option in [*options.transport, *options.lodging, *options.routes, *options.fx_rates]:
        assert option.mode == "MOCK"
        assert option.observed_at == tokyo_examples["clock_utc"]


def test_default_fixture_limits_each_category_and_keeps_required_routes(monkeypatch):
    options = _load(monkeypatch)
    assert [item.source_id for item in options.transport] == ["T-12", "T-99"]
    assert [item.source_id for item in options.lodging] == ["H-07", "H-09"]
    assert len(options.routes) == 3
    assert "R-09" in {route.source_id for route in options.routes}
    assert "R-T99" in {route.source_id for route in options.routes}
    assert [item.source_id for item in options.fx_rates] == ["FX-BASE", "FX-01"]


def test_demo_case_ignored_for_non_tokyo_destination(monkeypatch):
    # UC-03：演示场景只针对东京，目的地不匹配时不得泄漏东京证据。
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    options = load_demo_options("Jakarta", "Jakarta", "2026-11-16", "2026-11-18", "Asia/Jakarta")
    assert options.transport == []
    assert options.lodging == []
    assert options.routes == []
    assert options.fx_rates == []
    assert options.budget_defaults.meals["amount"] == "600.00"


def test_ttl_matches_br05(monkeypatch):
    options = _load(monkeypatch, "baseline")
    assert all(_lifetime(item) == settings.ttl_transport_minutes for item in options.transport)
    assert all(_lifetime(item) == settings.ttl_lodging_minutes for item in options.lodging)
    assert all(_lifetime(item) == settings.ttl_route_minutes for item in options.routes)
    assert all(_lifetime(item) == settings.ttl_fx_hours * 60 for item in options.fx_rates)


def test_base_fx_is_renamed_but_keeps_raw_source(monkeypatch):
    options = _load(monkeypatch, "baseline")
    base = next(item for item in options.fx_rates if item.source_id == "FX-BASE")
    raw = next(item for item in load_fixture()["fx_rates"] if item["from"] == item["to"])
    assert base.raw == raw
    assert base.raw["source_id"] == "FX-01"


def test_route_and_fx_helpers(monkeypatch):
    monkeypatch.delenv("SMARTTRIP_DEMO_CASE", raising=False)
    route = get_route("Airport", "Tokyo office")
    assert route is not None and route.source_id == "R-T99" and route.duration_min == 45
    rate = get_fx_rate("JPY", "CNY")
    assert rate is not None and rate.rate == "0.048" and rate.source_id == "FX-01"


def test_calendar_respects_consent_and_range():
    assert [slot["source_id"] for slot in read_calendar("2026-11-16", "2026-11-18", "Asia/Tokyo")] == ["CAL-01"]
    assert read_calendar("2026-11-16", "2026-11-18", "Asia/Tokyo", consented=False) == []
    assert read_calendar("2026-11-18", "2026-11-20", "Asia/Tokyo") == []

@pytest.mark.parametrize("case", [None, "baseline", "transfer_conflict", "missing_fx"])
def test_no_flights_outside_selected_dates(monkeypatch, case):
    _load(monkeypatch, case)
    options = load_demo_options("Shanghai", "Tokyo", "2026-12-16", "2026-12-18", "Asia/Tokyo")
    assert options.transport == []


def test_flight_dates_use_trip_timezone_and_include_endpoints(monkeypatch):
    monkeypatch.delenv("SMARTTRIP_DEMO_CASE", raising=False)
    def flight_ids(zone):
        return [f.source_id for f in load_demo_options(
            "Shanghai", "Tokyo", "2026-11-17", "2026-11-17", zone
        ).transport]
    assert flight_ids("Asia/Tokyo") == ["T-99"]
    assert flight_ids("America/New_York") == []
