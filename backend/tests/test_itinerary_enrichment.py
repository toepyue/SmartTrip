"""Tests for LIVE itinerary enrichment: Case A photo spots, daily visits, preference audit & overnight check-in fix."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx

from app.adapters.base import envelope, live_clock
from app.agent.deterministic_planner import DeterministicPlanner
from app.agent.itinerary_enricher import MAX_ACTIVITY_DATES, compute_free_windows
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
from app.services.export_service import render_html, render_ics


def _nyc_options(observed: datetime, *, overnight_arrival: bool = False) -> DemoOptions:
    # Flight arrives either late Jan 18 (same day) or Jan 19 18:55 EST (23:55 UTC, overnight!)
    arrive_utc = "2027-01-19T23:55:00Z" if overnight_arrival else "2027-01-19T02:00:00Z"
    depart_utc = "2027-01-18T08:25:00Z"
    flight = Transport.model_validate({
        **envelope("FL-NYC-1", "transport", observed, mode="LIVE"),
        "price": "1400.00", "currency": "USD",
        "airline": "Korean Air", "stops": 1,
        "depart_airport": "PVG", "arrive_airport": "JFK",
        "depart_utc": depart_utc, "arrive_utc": arrive_utc,
        "return_depart_utc": "2027-01-22T17:00:00Z", "return_arrive_utc": "2027-01-23T21:00:00Z",
        "return_depart_airport": "JFK", "return_arrive_airport": "PVG", "return_stops": 1,
    })
    hotel = Lodging.model_validate({
        **envelope("HB-NYC-1", "lodging", observed, mode="LIVE"),
        "price_per_night": "220.00", "nights": 4, "total": "880.00", "currency": "USD",
        "name": "The Gallivant Times Square", "room_type": "Standard Double",
        "latitude": 40.7604, "longitude": -73.9866, "zone_name": "Times Square / Midtown",
    })
    est_route = Route.model_validate({
        **envelope("R-EST-AIRPORT", "route", observed, mode="LIVE"),
        "from": "Airport", "to": "The Met Fifth Avenue", "duration_min": 52,
        "raw": {"from": "Airport", "to": "The Met Fifth Avenue", "duration_min": 52, "method": "osrm_estimate", "estimated": True},
    })
    fx = [
        Fx.model_validate({**envelope("FX-BASE", "fx", observed, mode="LIVE"), "from": "CNY", "to": "CNY", "rate": "1"}),
        Fx.model_validate({**envelope("FX-USD-CNY", "fx", observed, mode="LIVE"), "from": "USD", "to": "CNY", "rate": "7.200000"}),
    ]
    return DemoOptions(
        transport=[flight],
        lodging=[hotel],
        routes=[est_route],
        fx_rates=fx,
        budget_defaults=BudgetDefaults(
            meals={"amount": "1000.00", "currency": "CNY"},
            contingency={"amount": "500.00", "currency": "CNY"},
        ),
    )


def _nyc_confirmed(preferences: list[str], *, with_met_event: bool = True) -> ConfirmedInput:
    events = (
        [
            FixedEvent(
                id="E-01",
                title="Visit The Met Fifth Avenue",
                location="The Met Fifth Avenue",
                start_utc="2027-01-20T16:00:00Z",  # 11:00 EST
                end_utc="2027-01-20T18:00:00Z",    # 13:00 EST
                tz="America/New_York",
                locked=True,
            )
        ]
        if with_met_event
        else []
    )
    return ConfirmedInput(
        trip_id="t-nyc",
        input_version_id="iv-1",
        version_num=1,
        status="confirmed",
        origin="Shanghai",
        destination="New York",
        start_date="2027-01-18",
        end_date="2027-01-22",
        timezone="America/New_York",
        budget_amount="40000.00",
        currency="CNY",
        fixed_events=events,
        preferences=preferences,
    )


def test_long_trip_uses_all_nights_and_daily_costs():
    options = _nyc_options(live_clock())
    confirmed = _nyc_confirmed([], with_met_event=False)
    confirmed.end_date = "2027-01-31"
    options.transport[0].return_depart_utc = "2027-01-31T17:00:00Z"
    options.transport[0].return_arrive_utc = "2027-02-01T21:00:00Z"
    hotel = options.lodging[0]
    hotel.nights = 13
    hotel.total = "2860.00"
    planner = DeterministicPlanner()
    draft = planner.plan(confirmed, options).draft
    assert draft.validation.schedule.status == "pass"
    assert draft.validation.budget.category_totals["meals"] == "2800.00"
    assert any(i.item_id == "hotel_checkout" and i.start_utc.startswith("2027-01-31") for i in draft.items)
    version = {**draft.model_dump(mode="json"), "version_id": "long", "version_num": 1, "state": "Candidate"}
    assert "31 Jan 2027" in render_html(version, "New York")
    assert "DTSTART:20270131T170000Z" in render_ics(version, "New York", live_clock())
    hotel.nights = 2
    result = planner.plan(confirmed, options).draft.validation.schedule
    assert any(r.rule_id == "BR-04.overnight" and r.status == "fail" for r in result.rule_results)


def test_extreme_dates_keep_optional_windows_bounded_with_no_date_overflow():
    confirmed = _nyc_confirmed([], with_met_event=False)
    confirmed.timezone = "UTC"
    confirmed.end_date = "9999-12-31"
    windows = compute_free_windows(confirmed, [])
    assert len(windows) == MAX_ACTIVITY_DATES
    assert windows[0].day == confirmed.start_date
    assert windows[-1].day == confirmed.end_date


def test_overnight_arrival_never_schedules_hotel_checkin_before_flight_lands():
    observed = live_clock()
    options = _nyc_options(observed, overnight_arrival=True)
    confirmed = _nyc_confirmed(["subway from hotel"])
    outcome = DeterministicPlanner().plan(confirmed, options, now=None)
    items = {i.item_id: i for i in outcome.draft.items}
    assert items["hotel_checkin"].start_utc >= items["arrival"].end_utc
    assert any("arrives on 19 Jan 2027" in a for a in outcome.draft.validation.assumptions)


def test_case_a_ai_enrichment_produces_two_photo_spots_and_daily_visits_without_overlap():
    observed = live_clock()
    options = _nyc_options(observed, overnight_arrival=False)
    confirmed = _nyc_confirmed([
        "direct flight",
        "daily visits",
        "2 photo spots",
        "check opening hours",
        "subway from hotel",
    ])

    call_idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            # Call 1: option advisor
            content = {
                "transport_source_id": "FL-NYC-1",
                "lodging_source_id": "HB-NYC-1",
                "preference": None,
                "rationale": "Selected Midtown hotel convenient to subway lines.",
            }
        else:
            # Call 2: itinerary enricher (includes 1 deliberately overlapping item to verify deterministic rejection!)
            content = {
                "activities": [
                    {
                        "date": "2027-01-18",
                        "start_time": "04:00",
                        "end_time": "05:00",
                        "title": "Too early",
                        "location": "New York",
                        "category": "activity",
                    },
                    {
                        "date": "2027-01-19",
                        "start_time": "10:00",
                        "end_time": "12:00",
                        "title": "Central Park & Bethesda Terrace Walk",
                        "location": "Central Park, New York",
                        "category": "activity",
                        "rationale": "Classic Midtown-to-Central Park walk.",
                    },
                    {
                        "date": "2027-01-19",
                        "start_time": "16:00",
                        "end_time": "17:30",
                        "title": "Top of the Rock Skyline Golden Hour",
                        "location": "Rockefeller Center, New York",
                        "category": "photo_spot",
                        "rationale": "Unobstructed golden-hour skyline views of Empire State Building.",
                    },
                    {
                        # Overlaps LOCKED E-01 (11:00-13:00 EST) -> MUST be rejected deterministically!
                        "date": "2027-01-20",
                        "start_time": "11:30",
                        "end_time": "12:30",
                        "title": "Conflicting Event",
                        "location": "Times Square",
                        "category": "activity",
                        "rationale": "Should be dropped.",
                    },
                    {
                        "date": "2027-01-21",
                        "start_time": "15:30",
                        "end_time": "17:00",
                        "title": "DUMBO Manhattan Bridge Photo Stop",
                        "location": "Washington Street, DUMBO, Brooklyn",
                        "category": "photo_spot",
                        "rationale": "Iconic framed bridge street view in soft afternoon light.",
                    },
                ],
                "transit_guidance": {
                    "R-EST-HOTEL-E-01": {
                        "mode": "subway",
                        "lines": ["Q", "4/5/6"],
                        "boarding_station": "Times Sq-42 St",
                        "alighting_station": "86 St",
                        "transfers": 0,
                        "walk_min": 14,
                        "steps": [
                            "Walk 4 min to Times Sq-42 St.",
                            "Take uptown Q train to 86 St.",
                            "Walk 10 min west to The Met Fifth Avenue.",
                        ],
                    }
                },
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"prompt_tokens": 250, "completion_tokens": 200},
            },
        )

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.deepseek.test")
    ds = DeepSeekClient(api_key="test", base_url="https://api.deepseek.test", client=http, max_retries=0)
    planner = LlmPlanner(client=DeepSeekModelClient(client=ds), allow_route_network=False)

    outcome = planner.plan(confirmed, options, now=None, model_consent=True)
    draft = outcome.draft

    assert draft.validation.status == "Valid against evidence", draft.validation.reasons
    assert outcome.model_calls == 2

    photo_spots = [i for i in draft.items if i.item_type == "photo_spot"]
    activities = [i for i in draft.items if i.item_type == "activity"]
    assert len(photo_spots) == 2
    assert len(activities) == 1
    assert all(i.source_badge == "AI_SUGGESTED" for i in photo_spots + activities)
    assert all(i.notes for i in photo_spots)
    # Conflicting event must have been dropped deterministically
    assert not any(i.title == "Conflicting Event" for i in draft.items)
    # Direct flight requested but selected 1-stop -> explicit unmet preference note!
    assert any("direct flight" in a.lower() for a in draft.validation.assumptions)
    # Opening hours disclaimer must be surfaced cleanly without live API
    assert any("opening hours" in a.lower() for a in draft.validation.assumptions)


def test_case_a_unmet_photo_spots_explicitly_reported_when_ai_off():
    observed = live_clock()
    options = _nyc_options(observed, overnight_arrival=False)
    confirmed = _nyc_confirmed(["2 photo spots", "daily visits", "check opening hours"], with_met_event=False)
    planner = LlmPlanner(client=None, allow_route_network=False)

    outcome = planner.plan(confirmed, options, now=None, model_consent=False)
    assumptions_text = " ".join(outcome.draft.validation.assumptions).lower()
    assert "photo spots" in assumptions_text
    assert "ai model assistance was off" in assumptions_text
    assert "opening hours" in assumptions_text


def test_unrequested_lunch_and_sightseeing_activities_are_strictly_filtered_out():
    """User only asked for 'photo stop each day' + 'subway from hotel' -> NO unrequested lunch or sightseeing!"""
    observed = live_clock()
    options = _nyc_options(observed, overnight_arrival=False)
    confirmed = _nyc_confirmed(["photo stop each day", "subway from hotel"], with_met_event=False)

    call_idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            content = {
                "transport_source_id": "FL-NYC-1",
                "lodging_source_id": "HB-NYC-1",
                "preference": None,
                "rationale": "Selected Midtown hotel.",
            }
        else:
            # Simulate an overly eager LLM trying to inject unrequested lunch & extra sightseeing!
            content = {
                "activities": [
                    {
                        "date": "2027-01-19",
                        "start_time": "10:30",
                        "end_time": "11:30",
                        "title": "Times Square Photo Stop",
                        "location": "Times Square, Manhattan",
                        "category": "photo_spot",
                        "rationale": "Morning light on billboards.",
                        "hotel_subway": {
                            "lines": ["1", "2", "3"],
                            "boarding_station": "Times Sq-42 St",
                            "alighting_station": "Times Sq-42 St",
                            "transfers": 0,
                            "walk_min": 5,
                            "steps": ["Walk 5 min from hotel to Times Square."],
                        },
                    },
                    {
                        "date": "2027-01-19",
                        "start_time": "12:00",
                        "end_time": "13:30",
                        "title": "Lunch and Exploration at Grand Central Terminal",
                        "location": "Grand Central Terminal",
                        "category": "activity",
                        "rationale": "Midday break.",
                    },
                    {
                        "date": "2027-01-19",
                        "start_time": "14:00",
                        "end_time": "15:30",
                        "title": "Bryant Park and New York Public Library",
                        "location": "Bryant Park",
                        "category": "activity",
                        "rationale": "Unrequested sightseeing.",
                    },
                    {
                        "date": "2027-01-19",
                        "start_time": "16:30",
                        "end_time": "17:30",
                        "title": "Second Photo Stop Same Day",
                        "location": "Top of the Rock",
                        "category": "photo_spot",
                        "rationale": "Exceeds 1 per day cap.",
                    },
                    {
                        "date": "2027-01-20",
                        "start_time": "15:00",
                        "end_time": "16:30",
                        "title": "DUMBO Manhattan Bridge Photo Stop",
                        "location": "DUMBO, Brooklyn",
                        "category": "photo_spot",
                        "rationale": "Classic afternoon framing.",
                    },
                ],
                "transit_guidance": {},
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 180},
            },
        )

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.deepseek.test")
    ds = DeepSeekClient(api_key="test", base_url="https://api.deepseek.test", client=http, max_retries=0)
    planner = LlmPlanner(client=DeepSeekModelClient(client=ds), allow_route_network=False)

    outcome = planner.plan(confirmed, options, now=None, model_consent=True)
    draft = outcome.draft

    titles = [i.title for i in draft.items]
    assert not any("Lunch" in t or "Grand Central" in t for t in titles)
    assert not any("Bryant Park" in t for t in titles)
    assert not any("Second Photo Stop Same Day" in t for t in titles)
    photo_spots = [i for i in draft.items if i.item_type == "photo_spot"]
    assert len(photo_spots) == 2  # Exactly 1 on Jan 19 + 1 on Jan 20
    assert [i for i in draft.items if i.item_type == "activity"] == []
    # Subway route from hotel was requested -> transit item generated for photo stop days!
    transit_items = [i for i in draft.items if i.item_type == "transit"]
    assert len(transit_items) >= 1
    assert transit_items[0].transit_details is not None
    assert "The Gallivant Times Square" in transit_items[0].transit_details["from_label"]


def test_london_overnight_meeting_and_activity_without_model():
    options = _nyc_options(live_clock())
    flight = options.transport[0]
    flight.arrive_airport = "LHR"
    flight.return_depart_airport = "LHR"
    flight.depart_utc = "2026-12-20T14:00:00Z"
    flight.arrive_utc = "2026-12-21T06:25:00Z"
    flight.return_depart_utc = "2026-12-23T14:15:00Z"
    flight.return_arrive_utc = "2026-12-24T09:00:00Z"
    hotel = options.lodging[0]
    hotel.name = "Thistle London Heathrow Terminal 5"
    hotel.latitude, hotel.longitude = 51.48, -0.48
    confirmed = _nyc_confirmed([], with_met_event=False).model_copy(update={
        "destination": "London", "timezone": "Europe/London",
        "start_date": "2026-12-20", "end_date": "2026-12-23",
        "fixed_events": [FixedEvent(
            id="E-01", title="Client meeting", location="Canary Wharf",
            start_utc="2026-12-21T10:00:00Z", end_utc="2026-12-21T11:30:00Z",
            tz="Europe/London", locked=True,
        )],
    })
    result = LlmPlanner(client=None).plan(confirmed, options, model_consent=False)
    assert result.model_calls == 0
    items = result.draft.items
    assert any(i.locked and i.start_utc == "2026-12-21T10:00:00Z" and "Canary Wharf" in i.title for i in items)
    walks = [i for i in items if i.item_type == "activity"]
    assert {i.start_utc[:10] for i in walks} == {"2026-12-21", "2026-12-22"}
    assert any("Canary Wharf" in i.title for i in walks)
    for walk in walks:
        assert walk.source_badge == "ESTIMATED" and not walk.locked and walk.location
        assert all(it is walk or it.end_utc <= walk.start_utc or walk.end_utc <= it.start_utc for it in items)


def test_activities_respect_explicit_refusal_and_ai_outage():
    options = _nyc_options(live_clock())
    planner = LlmPlanner(client=None)
    for pref in ("no activities", "纯商务", "meetings only", "不要安排活动"):
        draft = planner.plan(_nyc_confirmed([pref]), options, model_consent=False).draft
        assert not any(i.item_type == "activity" for i in draft.items)
    for pref in ("activities", "活动", "daily visits"):
        draft = planner.plan(_nyc_confirmed([pref]), options, model_consent=True).draft
        assert any(i.item_type == "activity" and i.source_badge == "ESTIMATED" for i in draft.items)
