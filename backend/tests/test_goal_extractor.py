"""Unit & API tests for Phase 2 English AI goal extraction (mock-HTTP, zero real API calls)."""
from __future__ import annotations

import json
from datetime import date

import httpx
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
