"""Unit & API tests for Phase 2 English AI goal extraction (mock-HTTP, zero real API calls)."""
from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.deepseek_client import DeepSeekClient
from app.services.goal_extractor import extract_goal


def _mock_deepseek(payload_dict: dict, status: int = 200, capture: dict | None = None) -> DeepSeekClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if capture is not None:
            capture["body"] = json.loads(request.content)
        if status != 200:
            return httpx.Response(status, json={"error": "upstream failed"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(payload_dict)}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 80},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.deepseek.test")
    return DeepSeekClient(api_key="test-key", base_url="https://api.deepseek.test", client=client)


@pytest.mark.parametrize("goal,expected", [
    ("Dec 20 for 14 days", "2027-01-02"),
    ("Dec 20 for 14 nights", "2027-01-03"),
    ("2026-12-20 for 14 days, meeting 2026-12-22 10:00-11:00", "2027-01-02"),
    ("2026-12-20玩14天", "2027-01-02"),
    ("2026年12月20日玩14天", "2027-01-02"),
    ("12月20日住14晚", "2027-01-03"),
    ("Dec 20 for 365 days", "2027-12-19"),
])
def test_long_duration_survives_extraction_in_both_modes(goal, expected):
    # Even if the model truncates the trip, explicit duration wins.
    with_model = _mock_deepseek({"start_date": "2026-12-20", "end_date": "2026-12-26"})
    for model in (None, with_model):
        result = extract_goal(goal, today=date(2026, 11, 1), use_llm=model is not None, llm_client=model)
        assert result.draft.start_date == date(2026, 12, 20)
        assert result.draft.end_date == date.fromisoformat(expected)


@pytest.mark.parametrize("goal", [
    "Dec 20 for 0 days", "2026-12-20 for -10 days", "9999-12-31 for 2 days",
    "12月20日玩99999999999999999999999999991天",
])
def test_invalid_durations_leave_end_date_open(goal):
    result = extract_goal(goal, use_llm=False, today=date(2026, 11, 1))
    assert "end_date" in result.missing_fields


def test_llm_extract_fills_fields_and_fixed_events_and_redacts_pii():
    captured: dict = {}
    llm_json = {
        "origin": "Shanghai",
        "destination": "London",
        "start_date": "2026-12-20",
        "end_date": "2026-12-22",
        "timezone": "Europe/London",
        "budget_amount": "20000",
        "currency": "CNY",
        "preferences": ["direct flight", "near city center"],
        "fixed_events": [
            {
                "title": "Client meeting",
                "date": "2026-12-21",
                "start_time": "10:00",
                "end_time": "11:30",
                "location": "Canary Wharf",
            }
        ],
    }
    client = _mock_deepseek(llm_json, capture=captured)
    result = extract_goal(
        "Fly from Shanghai to London on Dec 20 for 3 days, budget 20000 CNY. "
        "Email alice@example.com for details. Meeting Dec 21 10:00-11:30 at Canary Wharf.",
        today=date(2026, 12, 16),
        llm_client=client,
    )

    # PII must be redacted before sending to DeepSeek
    sent_prompt = captured["body"]["messages"][1]["content"]
    assert "alice@example.com" not in sent_prompt
    assert "<redacted>" in sent_prompt

    assert result.extractor == "llm"
    assert result.missing_fields == []
    assert result.draft.origin == "Shanghai"
    assert result.draft.destination == "London"
    assert result.draft.timezone == "Europe/London"
    assert result.draft.budget_amount == "20000.00"
    assert result.draft.currency == "CNY"
    assert len(result.draft.fixed_events) == 1
    ev = result.draft.fixed_events[0]
    assert ev.title == "Client meeting"
    assert ev.start_utc.isoformat().replace("+00:00", "Z") == "2026-12-21T10:00:00Z"
    assert ev.end_utc.isoformat().replace("+00:00", "Z") == "2026-12-21T11:30:00Z"
    assert ev.location == "Canary Wharf"


def test_llm_failure_falls_back_to_english_rules():
    client = _mock_deepseek({}, status=503)
    result = extract_goal(
        "Trip from Shanghai to London from Dec 20 for 3 days, budget 20000 CNY, direct flight",
        today=date(2026, 12, 16),
        llm_client=client,
    )
    assert result.extractor == "rule_fallback"
    assert result.draft.origin == "Shanghai"
    assert result.draft.destination == "London"
    assert result.draft.timezone == "Europe/London"
    assert str(result.draft.start_date) == "2026-12-20"
    assert str(result.draft.end_date) == "2026-12-22"
    assert result.draft.budget_amount == "20000.00"
    assert result.draft.currency == "CNY"
    assert "direct flight" in result.draft.preferences
    assert result.missing_fields == []
    assert any("unavailable" in w.lower() for w in result.warnings)


def test_extract_endpoint_requires_auth_and_does_not_create_trip(database):
    with TestClient(app) as client:
        assert client.post("/api/v1/trips/extract", json={"raw_goal": "London"}).status_code == 401

        client.post(
            "/api/v1/auth/register",
            json={"username": "extractor_user", "password": "password12345"},
        ).raise_for_status()

        resp = client.post(
            "/api/v1/trips/extract",
            json={"raw_goal": "Fly from Shanghai to Paris 2026-12-20 to 2026-12-22, budget EUR 2500"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["extractor"] == "rule_fallback"
        assert body["draft"]["origin"] == "Shanghai"
        assert body["draft"]["destination"] == "Paris"
        assert body["draft"]["timezone"] == "Europe/Paris"
        assert body["draft"]["currency"] == "EUR"
        assert body["draft"]["budget_amount"] == "2500.00"
        # Preview extraction must NOT insert a Trip row
        assert client.get("/api/v1/trips").json() == []


def test_deepseek_retries_once_on_transient_503_and_succeeds():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, json={"error": "temporary"})
        return httpx.Response(
            200,
            json={
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "origin": "Shanghai",
                            "destination": "New York",
                            "start_date": "2027-01-18",
                            "end_date": "2027-01-22",
                            "timezone": "America/New_York",
                            "budget_amount": "40000",
                            "currency": "CNY",
                            "preferences": ["direct flight", "2 photo spots", "subway from hotel"],
                            "fixed_events": [],
                        })
                    }
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 60},
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.deepseek.test")
    ds = DeepSeekClient(
        api_key="test-key",
        base_url="https://api.deepseek.test",
        client=http_client,
        max_retries=1,
        retry_backoff_seconds=0.0,
    )
    res = extract_goal("From Shanghai to New York, 2027-01-18 to 2027-01-22, CNY 40000.", today=date(2026, 12, 17), llm_client=ds)
    assert attempts["count"] == 2
    assert res.extractor == "llm"
    assert "2 photo spots" in res.draft.preferences


def test_rule_fallback_extracts_ppt_case_a_preferences_and_fixed_event():
    goal = (
        "From Shanghai to New York, 2027-01-18 to 2027-01-22, CNY 40000. Direct flight. "
        "Plan daily visits. Pick 2 photo spots. Check hours at The Met Fifth Avenue for Jan 20 11:00-13:00. "
        "Route by subway from hotel to Met."
    )
    res = extract_goal(goal, use_llm=False, today=date(2026, 12, 17))
    assert res.extractor == "rule_fallback"
    assert res.missing_fields == []
    assert res.draft.origin == "Shanghai"
    assert res.draft.destination == "New York"
    assert str(res.draft.start_date) == "2027-01-18"
    assert str(res.draft.end_date) == "2027-01-22"
    assert res.draft.budget_amount == "40000.00"
    assert "direct flight" in res.draft.preferences
    assert "daily visits" in res.draft.preferences
    assert "2 photo spots" in res.draft.preferences
    assert "subway from hotel" in res.draft.preferences
    assert "check opening hours" in res.draft.preferences
    assert len(res.draft.fixed_events) == 1
    ev = res.draft.fixed_events[0]
    assert "Met Fifth Avenue" in ev.title
    assert ev.location == "The Met Fifth Avenue"


def test_rule_fallback_extracts_slide3_duration_and_client_meeting():
    goal = (
        "Fly from Shanghai to London on Dec 20 for 3 days, budget 20000 CNY, "
        "client meeting on Dec 21 10:00-11:30 at Canary Wharf."
    )
    res = extract_goal(goal, use_llm=False, today=date(2026, 12, 17))
    assert str(res.draft.start_date) == "2026-12-20"
    assert str(res.draft.end_date) == "2026-12-22"  # 3 days inclusive, NOT truncated to Dec 21!
    assert len(res.draft.fixed_events) == 1
    ev = res.draft.fixed_events[0]
    assert ev.title.lower() == "client meeting"
    assert ev.location == "Canary Wharf"
    assert ev.start_utc.isoformat().replace("+00:00", "Z") == "2026-12-21T10:00:00Z"


def test_rule_fallback_extracts_slide4_and_chinese_goal():
    slide4 = (
        "Shanghai to New York. Visit The Met Fifth Avenue on Wednesday Jan 20, 11:00–13:00. "
        "Check opening hours. Show a subway route from my hotel, when to leave and how long it takes. "
        "Suggest a photo stop each day."
    )
    res = extract_goal(slide4, use_llm=False, today=date(2026, 12, 17))
    assert res.draft.origin == "Shanghai"
    assert res.draft.destination == "New York"
    assert res.draft.timezone == "America/New_York"
    assert "subway from hotel" in res.draft.preferences
    assert "photo stop each day" in res.draft.preferences
    assert len(res.draft.fixed_events) == 1
    assert res.draft.fixed_events[0].location == "The Met Fifth Avenue"

    zh = "从上海去东京，12月20日到12月22日，预算12000元，直飞，推荐2个摄影点，坐地铁"
    res_zh = extract_goal(zh, use_llm=False, today=date(2026, 12, 17))
    assert res_zh.draft.origin == "Shanghai"
    assert res_zh.draft.destination == "Tokyo"
    assert res_zh.draft.currency == "CNY"
    assert res_zh.draft.budget_amount == "12000.00"
    assert "direct flight" in res_zh.draft.preferences
    assert "2 photo spots" in res_zh.draft.preferences
    assert "subway" in res_zh.draft.preferences


def test_rule_fallback_handles_typos_glued_punctuation_and_mmdd_meet():
    messy = (
        "Shanghai to New York. from2027-01-18 to 2027-01-22, busget CNY 40000."
        "Show a subway route from my hotel, when to leave and how long it takes. "
        "Suggest a photo stop each day.have a meet at 01-20 11:00-14:00"
    )
    res = extract_goal(messy, use_llm=False, today=date(2026, 12, 17))
    assert res.missing_fields == []
    assert res.draft.origin == "Shanghai"
    assert res.draft.destination == "New York"
    assert str(res.draft.start_date) == "2027-01-18"
    assert str(res.draft.end_date) == "2027-01-22"
    assert res.draft.budget_amount == "40000.00"
    assert res.draft.currency == "CNY"
    assert "photo stop each day" in res.draft.preferences
    assert "subway from hotel" in res.draft.preferences
    assert "daily visits" not in res.draft.preferences
    assert len(res.draft.fixed_events) == 1
    ev = res.draft.fixed_events[0]
    assert ev.title == "Meeting"
    assert ev.start_utc.isoformat().replace("+00:00", "Z") == "2027-01-20T16:00:00Z"
    assert ev.end_utc.isoformat().replace("+00:00", "Z") == "2027-01-20T19:00:00Z"


def test_chinese_full_date_and_timed_meeting():
    result = extract_goal("从北京去东京，2027年2月10日到2027年2月13日，预算18000元，出行坐地铁，"
                          "2月11日14:00-16:00在涩谷开会", use_llm=False)
    assert not result.missing_fields
    assert result.draft.start_date == date(2027, 2, 10) and result.draft.end_date == date(2027, 2, 13)
    assert result.draft.fixed_events[0].location == "涩谷"


def test_multiple_timed_events_in_one_sentence():
    result = extract_goal("From Shanghai to Paris, 2027-02-01 to 2027-02-04, budget 3500 EUR. "
                          "Morning meeting on Feb 2 09:30-11:00 at La Defense, "
                          "afternoon visit on Feb 2 14:30-16:30 at Louvre Museum.", use_llm=False)
    assert [e.location for e in result.draft.fixed_events] == ["La Defense", "Louvre Museum"]


def test_ambiguous_city_needs_a_choice():
    result = extract_goal("Fly from Shanghai to Tokyo or Osaka, 2027-02-15 to 2027-02-18, budget 15000 CNY.",
                          use_llm=False)
    assert "destination" in result.missing_fields and result.warnings
    assert extract_goal("去大阪", use_llm=False).draft.destination == "Osaka"


def test_llm_reconciles_london_duration_and_missing_client_meeting():
    result = extract_goal(
        "Fly from Shanghai to London on Dec 20 for 3 days, budget 20000 CNY, "
        "client meeting on Dec 21 10:00-11:30 at Canary Wharf.",
        today=date(2026, 12, 18),
        llm_client=_mock_deepseek({
            "origin": "Shanghai", "destination": "London", "timezone": "Europe/London",
            "start_date": "2026-12-20", "end_date": "2026-12-23",
            "budget_amount": "20000", "currency": "CNY", "fixed_events": [], "preferences": ["none"],
        }),
    )
    assert result.extractor == "llm" and result.missing_fields == []
    assert result.draft.start_date == date(2026, 12, 20)
    assert result.draft.end_date == date(2026, 12, 22)
    assert result.draft.preferences == []
    event, = result.draft.fixed_events
    assert event.locked and event.location == "Canary Wharf"
    assert event.start_utc.isoformat() == "2026-12-21T10:00:00+00:00"
    assert event.end_utc.isoformat() == "2026-12-21T11:30:00+00:00"


def test_llm_meeting_uses_explicit_end_time_and_venue_exactly_once():
    result = extract_goal(
        "Shanghai to London. Client meeting Dec 21 10:00-11:30 at Canary Wharf.",
        today=date(2026, 12, 18),
        llm_client=_mock_deepseek({
            "destination": "London",
            "fixed_events": [
                {"title": "Client meeting", "date": "2026-12-21", "start_time": "10:00"},
            ],
        }),
    )
    event, = result.draft.fixed_events
    assert event.location == "Canary Wharf"
    assert event.end_utc.isoformat() == "2026-12-21T11:30:00+00:00"


def test_activity_requests_and_opt_out_are_explicit_in_both_extractors():
    for prompt in ("Please plan activities.", "Add an activity.", "每天安排活动。"):
        assert "daily visits" in extract_goal(prompt, use_llm=False).draft.preferences
        llm = _mock_deepseek({"preferences": ["none"]})
        assert extract_goal(prompt, llm_client=llm).draft.preferences == ["daily visits"]
    for prompt in ("No activities.", "Don't add any activities.", "不要安排活动。", "不需要额外景点。"):
        assert extract_goal(prompt, use_llm=False).draft.preferences == ["no activities"]
        llm = _mock_deepseek({"preferences": ["daily visits", "sightseeing", "direct flight"]})
        assert extract_goal(prompt, llm_client=llm).draft.preferences == ["direct flight", "no activities"]
