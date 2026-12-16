"""Phase 3 tests: Fixed-event-aware flight selection, OSM/OSRM routing + fallback, and LIVE rich itinerary."""
from __future__ import annotations

import httpx

from app.adapters.base import envelope, live_clock
from app.adapters.live.ignav_adapter import IgnavAdapter
from app.adapters.live.route_live_adapter import LiveRouteAdapter
from app.agent.deterministic_planner import DeterministicPlanner
from app.agent.state import (
    BudgetDefaults,
    ConfirmedInput,
    DemoOptions,
    FixedEvent,
    Fx,
    Lodging,
    Route,
    Transport,
)


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://mock.test")


def test_live_route_adapter_uses_osrm_then_falls_back_to_city_baseline():
    # 1) OSRM + Nominatim succeed
    nom = _mock_client(lambda req: httpx.Response(200, json=[{"lat": "51.5054", "lon": "-0.0235"}]))
    osrm = _mock_client(lambda req: httpx.Response(200, json={"routes": [{"duration": 2400.0}]}))  # 40 min
    adapter = LiveRouteAdapter(nominatim_client=nom, osrm_client=osrm)
    route = adapter.estimate_airport_to_location("London", "Canary Wharf")
    assert route.mode == "LIVE"
    assert route.from_ == "Airport"
    assert route.to == "Canary Wharf"
    assert route.duration_min == 60  # 40 min road + 20 min airport exit overhead
    assert route.raw["method"] == "osrm_estimate"
    assert route.raw["estimated"] is True
    adapter.close()

    # 2) OSRM fails -> falls back to London city airport baseline (50 min)
    nom_fail = _mock_client(lambda req: httpx.Response(503))
    osrm_fail = _mock_client(lambda req: httpx.Response(503))
    fallback = LiveRouteAdapter(nominatim_client=nom_fail, osrm_client=osrm_fail)
    route_fb = fallback.estimate_airport_to_location("London", "Canary Wharf")
    assert route_fb.duration_min == 50
    assert route_fb.raw["method"] == "city_airport_baseline"
    assert route_fb.raw["estimated"] is True
    fallback.close()


def test_planner_picks_earlier_flight_that_makes_locked_meeting():
    observed = live_clock()
    # Cheaper flight arrives AFTER the 14:00 meeting; slightly pricier flight arrives at 11:00 (makes it!).
    late_cheap = Transport.model_validate({
        **envelope("FL-LATE", "transport", observed, mode="LIVE"),
        "price": "500.00", "currency": "USD",
        "airline": "Budget Air", "flight_number": "BA901",
        "depart_airport": "PVG", "arrive_airport": "LHR", "stops": 1,
        "depart_utc": "2026-12-20T05:00:00Z", "arrive_utc": "2026-12-20T15:30:00Z",
    })
    early_ok = Transport.model_validate({
        **envelope("FL-EARLY", "transport", observed, mode="LIVE"),
        "price": "720.00", "currency": "USD",
        "airline": "British Airways", "flight_number": "BA168",
        "depart_airport": "PVG", "arrive_airport": "LHR", "stops": 0,
        "depart_utc": "2026-12-20T01:00:00Z", "arrive_utc": "2026-12-20T11:00:00Z",
        "return_depart_utc": "2026-12-22T18:00:00Z", "return_arrive_utc": "2026-12-23T06:00:00Z",
        "return_flight_number": "BA169", "return_depart_airport": "LHR",
        "return_arrive_airport": "PVG", "return_stops": 0,
    })
    hotel = Lodging.model_validate({
        **envelope("HB-LON-1", "lodging", observed, mode="LIVE"),
        "price_per_night": "180.00", "nights": 2, "total": "360.00", "currency": "GBP",
        "name": "Canary Riverside Hotel", "room_type": "Standard Double",
    })
    est_route = Route.model_validate({
        **envelope("R-EST-AIRPORT", "route", observed, mode="LIVE"),
        "from": "Airport", "to": "Canary Wharf", "duration_min": 50,
        "raw": {"from": "Airport", "to": "Canary Wharf", "duration_min": 50, "method": "city_airport_baseline", "estimated": True},
    })
    fx = [
        Fx.model_validate({**envelope("FX-BASE", "fx", observed, mode="LIVE"), "from": "CNY", "to": "CNY", "rate": "1"}),
        Fx.model_validate({**envelope("FX-USD-CNY", "fx", observed, mode="LIVE"), "from": "USD", "to": "CNY", "rate": "7.200000"}),
        Fx.model_validate({**envelope("FX-GBP-CNY", "fx", observed, mode="LIVE"), "from": "GBP", "to": "CNY", "rate": "9.100000"}),
    ]
    options = DemoOptions(
        transport=[late_cheap, early_ok],
        lodging=[hotel],
        routes=[est_route],
        fx_rates=fx,
        budget_defaults=BudgetDefaults(
            meals={"amount": "600.00", "currency": "CNY"},
            contingency={"amount": "300.00", "currency": "CNY"},
        ),
    )
    confirmed = ConfirmedInput(
        trip_id="t-lon", input_version_id="iv-1", version_num=1, status="confirmed",
        origin="Shanghai", destination="London",
        start_date="2026-12-20", end_date="2026-12-22", timezone="Europe/London",
        budget_amount="20000.00", currency="CNY",
        fixed_events=[
            FixedEvent(
                id="E-01", title="Client meeting", location="Canary Wharf",
                start_utc="2026-12-20T14:00:00Z", end_utc="2026-12-20T15:00:00Z",
                tz="Europe/London", locked=True,
            ),
        ],
        preferences=[],
    )

    outcome = DeterministicPlanner().plan(confirmed, options, now=None)
    draft = outcome.draft
    assert draft.validation.status == "Valid against evidence", draft.validation.reasons
    # Must select FL-EARLY instead of cheaper FL-LATE!
    source_ids = {s.source_id for s in draft.evidence}
    assert "FL-EARLY" in source_ids
    assert "FL-LATE" not in source_ids
    assert "FX-GBP-CNY" in source_ids
    assert "FX-USD-CNY" in source_ids

    # Rich LIVE timeline includes outbound flight, check-in, locked meeting, check-out, return flight
    item_ids = [item.item_id for item in draft.items]
    assert "arrival" in item_ids
    assert "hotel_checkin" in item_ids
    assert "E-01" in item_ids
    assert "hotel_checkout" in item_ids
    assert "return_flight" in item_ids
    flight_item = next(i for i in draft.items if i.item_id == "arrival")
    assert "BA168" in flight_item.title and "Direct" in flight_item.title
    assert any("baseline" in a.lower() for a in draft.validation.assumptions)


def test_ignav_round_trip_populates_inbound_return_fields():
    rt_payload = {
        "observed_at": "2026-12-16T10:00:00Z",
        "itineraries": [
            {
                "ignav_id": "igv-rt-1",
                "price": {"amount": 680, "currency": "USD"},
                "cabin_class": "economy",
                "outbound": {
                    "duration_minutes": 180,
                    "segments": [{
                        "operating_carrier_name": "ANA",
                        "flight_number": "NH920",
                        "departure_airport": "PVG",
                        "arrival_airport": "NRT",
                        "departure_time_utc": "2026-12-20T02:00:00Z",
                        "arrival_time_utc": "2026-12-20T05:00:00Z",
                        "duration_minutes": 180,
                    }],
                },
                "inbound": {
                    "duration_minutes": 200,
                    "segments": [{
                        "operating_carrier_name": "ANA",
                        "flight_number": "NH919",
                        "departure_airport": "NRT",
                        "arrival_airport": "PVG",
                        "departure_time_utc": "2026-12-22T09:00:00Z",
                        "arrival_time_utc": "2026-12-22T12:20:00Z",
                        "duration_minutes": 200,
                    }],
                },
            }
        ],
    }
    adapter = IgnavAdapter(api_key="k", client=_mock_client(lambda req: httpx.Response(200, json=rt_payload)))
    res = adapter.search_round_trip("Shanghai", "Tokyo", "2026-12-20", "2026-12-22")
    assert len(res) == 1
    assert res[0].flight_number == "NH920"
    assert res[0].return_flight_number == "NH919"
    assert res[0].return_depart_airport == "NRT"
    assert res[0].return_arrive_airport == "PVG"
    assert res[0].return_stops == 0
