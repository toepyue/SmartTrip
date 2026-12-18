"""Tests for Slide 5 Proactive Agent closed-loop workflow & deterministic conflict breakdown."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import main
from app.agent.proactive_agent import apply_quick_action, diagnose_version, missing_required_fields


def _register(client: TestClient, username: str) -> None:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "travel-test-only"},
    ).raise_for_status()


def test_change_and_extend_long_trip_while_protecting_locked_dates():
    draft = {
        "origin": "Shanghai", "destination": "London", "timezone": "Europe/London",
        "budget_amount": "20000.00", "currency": "CNY",
        "start_date": "2027-01-01", "end_date": "2027-01-07",
        "fixed_events": [{"start_utc": "2027-01-04T10:00:00Z"}],
    }
    extended, _, replan = apply_quick_action(draft, "shift_start_earlier", None, "zh")
    assert replan and extended["start_date"] == "2026-12-31"
    dates = {"start_date": "2027-01-02", "end_date": "2027-02-28"}
    adjusted, _, replan = apply_quick_action(draft, "adjust_dates", dates, "en")
    assert replan and adjusted["end_date"] == dates["end_date"]
    assert not missing_required_fields(adjusted)
    for start in ("2027-01-05", "2027-03-01"):
        _, _, replan = apply_quick_action(adjusted, "adjust_dates", {**dates, "start_date": start}, "zh")
        assert not replan


def test_diagnose_version_computes_exact_decimal_over_budget_breakdown_slide5():
    """Verify exact Decimal math matching Slide 5's over-budget conflict breakdown."""
    confirmed = {
        "origin": "Shanghai",
        "destination": "New York",
        "start_date": "2027-01-18",
        "end_date": "2027-01-22",  # 4 nights
        "budget_amount": "12000.00",
        "currency": "CNY",
    }
    version = {
        "version_id": "v-over",
        "version_num": 1,
        "items": [],
        "validation": {
            "status": "Invalid",
            "reasons": ["The itinerary exceeds the confirmed budget."],
            "assumptions": [],
            "budget": {
                "status": "fail",
                "error_code": "OVER_BUDGET",
                "base_currency": "CNY",
                "category_totals": {
                    "transport": "8537.49",
                    "lodging": "12604.35",
                    "meals": "1000.00",
                    "contingency": "500.00",
                },
                "grand_total": "22641.84",
                "headroom": "-10641.84",
            },
            "schedule": {"status": "pass", "error_code": None, "rule_results": []},
        },
    }

    stage, msg = diagnose_version(confirmed, version, "zh")
    assert stage == "conflict"
    assert msg["kind"] == "budget_conflict"
    bd = msg["breakdown"]
    assert bd["confirmed_budget"] == "12000.00"
    assert bd["grand_total"] == "22641.84"
    assert bd["over_by"] == "10641.84"
    assert bd["flight_cost"] == "8537.49"
    assert bd["meals_and_contingency"] == "1500.00"
    assert bd["remaining_for_lodging"] == "1962.51"
    assert bd["nights"] == 4

    assert "12,000.00" in msg["content"]
    assert "22,641.84" in msg["content"]
    assert "10,641.84" in msg["content"]
    assert "1,962.51" in msg["content"]
    assert "固定日程" in msg["content"]

    option_ids = [o["id"] for o in msg["options"]]
    assert option_ids == [
        "lower_hotel_tier",
        "accept_more_stops",
        "adjust_dates",
        "shorten_trip",
        "increase_budget",
        "custom",
    ]
    inc = next(o for o in msg["options"] if o["id"] == "increase_budget")
    assert inc["suggested_value"] == "22700.00"


def test_quick_actions_preserve_locked_events_and_guard_shorten_trip():
    base_draft = {
        "origin": "Shanghai",
        "destination": "Tokyo",
        "start_date": "2026-11-16",
        "end_date": "2026-11-18",
        "timezone": "Asia/Tokyo",
        "budget_amount": "3000.00",
        "currency": "CNY",
        "preferences": ["direct flight"],
        "fixed_events": [
            {
                "id": "E-01",
                "title": "Client meeting",
                "start_utc": "2026-11-18T01:00:00Z",
                "end_utc": "2026-11-18T02:00:00Z",
                "tz": "Asia/Tokyo",
                "location": "Tokyo office",
                "locked": True,
            }
        ],
    }

    # Cannot shorten past locked event on Nov 18!
    d1, msg1, replan1 = apply_quick_action(base_draft, "shorten_trip", None, "zh")
    assert replan1 is False
    assert d1["end_date"] == "2026-11-18"
    assert "2026-11-18" in msg1

    # Accepting more stops removes direct flight & preserves locked event
    d2, _, replan2 = apply_quick_action(base_draft, "accept_more_stops", None, "en")
    assert replan2 is True
    assert "direct flight" not in [p.lower() for p in d2["preferences"]]
    assert len(d2["fixed_events"]) == 1 and d2["fixed_events"][0]["id"] == "E-01"


def test_proactive_agent_full_closed_loop_api_and_account_isolation(database, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("SMARTTRIP_LIVE", raising=False)

    with TestClient(main.app) as client:
        # 1) Unauthenticated -> 401
        assert client.post("/api/v1/agent/sessions", json={}).status_code == 401

        _register(client, "ProactiveOwner")

        empty = client.post("/api/v1/agent/sessions", json={}).raise_for_status().json()
        assert empty["model_consent"] is False
        # 2) Start with INCOMPLETE Chinese request -> Agent proactively asks missing fields
        s1 = client.post(
            "/api/v1/agent/sessions",
            json={"initial_message": "从上海去东京，预算3000元", "model_consent": False},
        ).raise_for_status().json()
        sid = s1["session_id"]
        assert s1["language"] == "zh"
        assert s1["stage"] == "collecting"
        assert "start_date" in s1["missing_fields"]
        assert s1["draft"]["origin"] == "Shanghai"
        assert s1["draft"]["destination"] == "Tokyo"
        assert s1["draft"]["budget_amount"] == "3000.00"

        # 3) User supplies dates -> Agent merges, plans, detects OVER_BUDGET (3000 vs 4800)!
        s2 = client.post(
            f"/api/v1/agent/sessions/{sid}/message",
            json={"text": "2026-11-16 到 2026-11-18", "auto_plan": True},
        ).raise_for_status().json()
        assert s2["stage"] == "conflict"
        assert s2["trip_id"] is not None
        attached = client.post("/api/v1/agent/sessions", json={"trip_id": s2["trip_id"]}).raise_for_status().json()
        assert attached["model_consent"] is False
        assert s2["last_version_id"] is not None
        last_msg = s2["messages"][-1]
        assert last_msg["kind"] == "budget_conflict"
        assert last_msg["breakdown"]["over_by"] == "1800.00"

        # 4) User clicks "increase_budget" to 5000 -> Agent replans & produces Valid against evidence!
        s3 = client.post(
            f"/api/v1/agent/sessions/{sid}/message",
            json={
                "action_id": "increase_budget",
                "action_payload": {"budget_amount": "5000.00"},
                "text": "提高预算至 CNY 5,000.00",
                "auto_plan": True,
            },
        ).raise_for_status().json()
        assert s3["stage"] == "review"
        assert s3["latest_version"]["validation"]["status"] == "Valid against evidence"
        assert s3["messages"][-1]["kind"] == "review_itinerary"

        # 5) User is satisfied -> atomic accept saves final plan!
        s4 = client.post(f"/api/v1/agent/sessions/{sid}/accept", json={}).raise_for_status().json()
        assert s4["stage"] == "accepted"
        assert s4["latest_version"]["state"] == "Accepted"

        # 6) Cross-account isolation -> 404
        with TestClient(main.app) as other:
            _register(other, "ProactiveStranger")
            assert other.get(f"/api/v1/agent/sessions/{sid}").status_code == 404
            assert other.post(f"/api/v1/agent/sessions/{sid}/message", json={"text": "hi"}).status_code == 404


def test_agent_blocks_concurrent_replan_without_changing_inputs(database):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.db.models import AgentRun, Trip

    with TestClient(main.app) as client:
        _register(client, "ConcurrentAgent")
        session = client.post("/api/v1/agent/sessions", json={
            "initial_message": "From Shanghai to Tokyo, 2026-11-16 to 2026-11-18, CNY 5000",
        }).raise_for_status().json()
        url = f"/api/v1/agent/sessions/{session['session_id']}/plan"
        trip_id = client.post(url, json={}).raise_for_status().json()["trip_id"]
        with Session(database) as db:
            current = db.get(Trip, trip_id).current_input_version_id
            db.add(AgentRun(trip_id=trip_id, input_version_id=current, status="Running"))
            db.commit()
        res = client.post(url, json={})
        assert res.status_code == 409 and res.json()["error"]["code"] == "RUN_ACTIVE"
        with Session(database) as db:
            assert db.scalar(select(Trip.current_input_version_id).where(Trip.id == trip_id)) == current


def test_agent_return_only_keeps_departure():
    from app.agent.proactive_agent import merge_draft_from_text

    draft, _ = merge_draft_from_text({"start_date": "2027-01-18"}, "返程 2027-01-22", use_llm=False)
    assert (draft["start_date"], draft["end_date"]) == ("2027-01-18", "2027-01-22")
