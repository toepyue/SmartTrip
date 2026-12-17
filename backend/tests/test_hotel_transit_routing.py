"""Tests for Case B: Hotel-origin subway transit routing (from Hotel -> Venue, NOT Airport)."""
from __future__ import annotations

import json

import httpx

from app.adapters.base import envelope, live_clock
from app.adapters.live.route_live_adapter import LiveRouteAdapter
from app.agent.llm_planner import DeepSeekModelClient, LlmPlanner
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
from app.services.deepseek_client import DeepSeekClient


def _mock_route_adapter() -> LiveRouteAdapter:
    def nom_handler(request: httpx.Request) -> httpx.Response:
        q = str(request.url.params.get("q", "")).lower()
        if "met" in q or "fifth avenue" in q:
            return httpx.Response(200, json=[{
                "lat": "40.7794",
                "lon": "-73.9632",
                "display_name": "The Metropolitan Museum of Art, 1000, Fifth Avenue, Upper East Side, Manhattan, New York",
            }])
        return httpx.Response(200, json=[{
            "lat": "40.7604",
            "lon": "-73.9866",
            "display_name": "The Gallivant Times Square, Midtown, Manhattan, New York",
        }])

    def osrm_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"routes": [{"duration": 1080.0}]})  # 18 min road

    nom = httpx.Client(transport=httpx.MockTransport(nom_handler), base_url="https://nom.test")
    osrm = httpx.Client(transport=httpx.MockTransport(osrm_handler), base_url="https://osrm.test")
    return LiveRouteAdapter(nominatim_client=nom, osrm_client=osrm)


def _case_b_fixture():
    observed = live_clock()
    flight = Transport.model_validate({
        **envelope("FL-EK-1", "transport", observed, mode="LIVE"),
        "price": "1550.00", "currency": "USD",
        "airline": "Emirates", "stops": 2,
        "depart_airport": "PVG", "arrive_airport": "JFK",
        "depart_utc": "2027-01-18T12:00:00Z", "arrive_utc": "2027-01-19T23:55:00Z",  # Tue 19 Jan 18:55 EST
    })
    hotel = Lodging.model_validate({
        **envelope("HB-GAL-1", "lodging", observed, mode="LIVE"),
        "price_per_night": "210.00", "nights": 4, "total": "840.00", "currency": "USD",
        "name": "The Gallivant Times Square", "room_type": "Standard Double",
        "latitude": 40.7604, "longitude": -73.9866,
    })
    airport_route = Route.model_validate({
        **envelope("R-EST-AIRPORT", "route", observed, mode="LIVE"),
        "from": "Airport", "to": "1000 Fifth Avenue, New York", "duration_min": 52,
        "raw": {"from": "Airport", "to": "1000 Fifth Avenue, New York", "duration_min": 52, "method": "osrm_estimate", "estimated": True},
    })
    fx = [
        Fx.model_validate({**envelope("FX-BASE", "fx", observed, mode="LIVE"), "from": "CNY", "to": "CNY", "rate": "1"}),
        Fx.model_validate({**envelope("FX-USD-CNY", "fx", observed, mode="LIVE"), "from": "USD", "to": "CNY", "rate": "7.200000"}),
    ]
    options = DemoOptions(
        transport=[flight],
        lodging=[hotel],
        routes=[airport_route],
        fx_rates=fx,
        budget_defaults=BudgetDefaults(
            meals={"amount": "1000.00", "currency": "CNY"},
            contingency={"amount": "500.00", "currency": "CNY"},
        ),
    )
    confirmed = ConfirmedInput(
        trip_id="t-nyc-b",
        input_version_id="iv-b",
        version_num=1,
        status="confirmed",
        origin="Shanghai",
        destination="New York",
        start_date="2027-01-18",
        end_date="2027-01-22",
        timezone="America/New_York",
        budget_amount="40000.00",
        currency="CNY",
        fixed_events=[
            FixedEvent(
                id="E-01",
                title="Visit The Met Fifth Avenue",
                location="1000 Fifth Avenue, New York",
                start_utc="2027-01-20T16:00:00Z",  # Wed 20 Jan 11:00 EST
                end_utc="2027-01-20T18:00:00Z",    # Wed 20 Jan 13:00 EST
                tz="America/New_York",
                locked=True,
            ),
        ],
        preferences=["subway from hotel", "photo stop each day", "check opening hours"],
    )
    return confirmed, options


def test_case_b_next_day_met_visit_routes_from_hotel_not_airport_even_without_ai():
    confirmed, options = _case_b_fixture()
    route_adapter = _mock_route_adapter()
    try:
        planner = LlmPlanner(client=None, route_adapter=route_adapter)
        outcome = planner.plan(confirmed, options, now=None, model_consent=False)
        draft = outcome.draft

        source_map = {s.source_id: s for s in draft.evidence}
        # Next-day visit must replace Airport->Venue with Airport->Hotel + Hotel->Venue!
        assert "R-EST-AIRPORT" not in source_map
        assert "R-EST-AIRPORT-HOTEL" in source_map
        assert "R-EST-HOTEL-E-01" in source_map

        hotel_src = source_map["R-EST-HOTEL-E-01"]
        assert "The Gallivant Times Square" in hotel_src.payload["from"]
        assert "1000 Fifth Avenue" in hotel_src.payload["to"]
        assert hotel_src.payload["transit_mode"] == "subway"
        assert hotel_src.payload["departure_local"] < "11:00"
        assert hotel_src.payload["arrival_local"] <= "11:00"

        transit_item = next(i for i in draft.items if i.item_id == "transit_E-01")
        assert transit_item.item_type == "transit"
        assert transit_item.evidence_ids == ["R-EST-HOTEL-E-01"]
        assert transit_item.start_utc < "2027-01-20T16:00:00Z"
        assert transit_item.transit_details is not None
        assert "The Gallivant Times Square" in transit_item.transit_details["from_label"]
    finally:
        route_adapter.close()


def test_case_b_with_ai_enriches_subway_lines_stations_transfers_and_privacy():
    confirmed, options = _case_b_fixture()
    route_adapter = _mock_route_adapter()
    captured_prompts: list[str] = []

    def ds_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_prompts.append(body["messages"][1]["content"])
        if len(captured_prompts) == 1:
            resp = {"transport_source_id": "FL-EK-1", "lodging_source_id": "HB-GAL-1", "preference": None, "rationale": "Central hotel."}
        else:
            resp = {
                "activities": [
                    {
                        "date": "2027-01-20",
                        "start_time": "15:00",
                        "end_time": "16:30",
                        "title": "Central Park Bow Bridge Photo Stop",
                        "location": "Bow Bridge, Central Park",
                        "category": "photo_spot",
                        "rationale": "Soft afternoon reflections across the lake.",
                    }
                ],
                "transit_guidance": {
                    "R-EST-HOTEL-E-01": {
                        "mode": "subway",
                        "lines": ["Q"],
                        "boarding_station": "Times Sq-42 St",
                        "alighting_station": "86 St (2nd Ave)",
                        "transfers": 0,
                        "walk_min": 14,
                        "steps": [
                            "Walk 4 min from hotel to Times Sq-42 St.",
                            "Ride uptown Q train 4 stops to 86 St.",
                            "Walk 10 min west to The Met Fifth Avenue.",
                        ],
                    }
                },
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(resp)}}], "usage": {"prompt_tokens": 200, "completion_tokens": 180}})

    http = httpx.Client(transport=httpx.MockTransport(ds_handler), base_url="https://api.deepseek.test")
    ds = DeepSeekClient(api_key="test", base_url="https://api.deepseek.test", client=http, max_retries=0)
    try:
        planner = LlmPlanner(client=DeepSeekModelClient(client=ds), route_adapter=route_adapter)
        outcome = planner.plan(confirmed, options, now=None, model_consent=True)
        draft = outcome.draft

        # Privacy check: fixed event title ("Visit The Met Fifth Avenue") must NOT be sent to DeepSeek!
        assert all("Visit The Met Fifth Avenue" not in p for p in captured_prompts)
        # House number "1000 Fifth Avenue" must also not leak to DeepSeek (Nominatim public area used instead)
        assert all("1000 Fifth Avenue" not in p for p in captured_prompts)

        transit_item = next(i for i in draft.items if i.item_id == "transit_E-01")
        td = transit_item.transit_details
        assert td is not None
        assert td["lines"] == ["Q"]
        assert td["boarding_station"] == "Times Sq-42 St"
        assert td["alighting_station"] == "86 St (2nd Ave)"
        assert td["transfers"] == 0
        assert td["walk_min"] == 14
        assert len(td["steps"]) == 3

        hotel_src = next(s for s in draft.evidence if s.source_id == "R-EST-HOTEL-E-01")
        assert hotel_src.payload["lines"] == ["Q"]
        assert hotel_src.payload["boarding_station"] == "Times Sq-42 St"
    finally:
        route_adapter.close()
