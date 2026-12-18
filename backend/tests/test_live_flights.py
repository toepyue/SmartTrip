import json
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import main
from app.adapters import live_flights as supplier
from app.agent import llm_planner


def flight(start, origin="PVG", destination="JFK", number="XX200", price=3800):
    returning = origin == "JFK"
    return {"price": price, "flights": [{
        "departure_airport": {"id": origin, "time": f"{start} 12:00"},
        "arrival_airport": {"id": destination, "time": f"{start + timedelta(days=returning)} 16:00"},
        "flight_number": number, "airline": "Contract test airline",
    }]}


@pytest.fixture
def client(database):
    with TestClient(main.app) as conn:
        conn.post("/api/v1/auth/register", json={"username": "FlightTest", "password": "flight-test-password"}).raise_for_status()
        yield conn


@pytest.fixture
def travel():
    start = date.today() + timedelta(days=35)
    return {"origin": "上海", "destination": "Newyork", "start_date": str(start), "end_date": str(start + timedelta(days=4))}


def request_plan(client, body, key=None):
    return client.post("/api/v1/flight-itineraries", json=body, headers={"Idempotency-Key": key or str(uuid4())})


def stub_search(monkeypatch, results=None):
    calls = []
    monkeypatch.setenv("SERPAPI_API_KEY", "test-only")
    def reply(req, _provider):
        q = parse_qs(urlsplit(req.full_url).query)
        calls.append(q)
        day = date.fromisoformat(q["outbound_date"][0])
        origin, dest = ("PVG", "JFK") if "PVG" in q["departure_id"][0] else ("JFK", "PVG")
        rows = [flight(day, origin, dest)] if results is None else results
        return {"search_metadata": {"id": "test-search", "status": "Success"}, "best_flights": rows}
    monkeypatch.setattr(supplier, "provider_json", reply)
    return calls


def test_live_search_consent_replay_and_version(client, travel, monkeypatch):
    calls = stub_search(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only")
    prompts = []
    def answer(req, _provider):
        data = json.loads(req.data)
        prompts.append(data["messages"][-1]["content"])
        day = json.loads(prompts[-1])["pairs"][0]["free_days"]["first"]
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "pair": 0, "ideas": [{"day": day, "activity": "Visit a park"}]})}}]}
    monkeypatch.setattr(llm_planner, "provider_json", answer)
    key = str(uuid4())
    body = {**travel, "model_consent": True}
    first = request_plan(client, body, key).raise_for_status().json()
    assert request_plan(client, body, key).json() == first
    assert len(prompts) == 1 and len(calls) == 2 and all(q["type"] == ["2"] for q in calls)
    assert calls[0]["outbound_date"] == [travel["start_date"]] and calls[1]["outbound_date"] == [travel["end_date"]]
    assert all("FlightTest" not in p and "test-only" not in p for p in prompts)
    root = "/api/v1/trips/" + first["trip_id"]
    path = root + "/versions/" + first["version_id"]
    version = client.get(path).raise_for_status().json()
    assert [s["mode"] for s in version["evidence"]] == ["LIVE", "LIVE"]
    assert version["validation"]["budget"]["grand_total"] == "7600.00"
    assert version["items"][0]["tz"] == "Asia/Shanghai" and version["items"][1]["tz"] == "America/New_York"
    assert version["validation"]["day_ideas"][0]["activity"] == "Visit a park"
    assert client.get(root + "/runs/" + first["run_id"]).json()["model_calls_count"] == 1
    assert client.post(path + "/accept", json={"base_version_id": None}, headers={"Idempotency-Key": str(uuid4())}).status_code == 200
    exported = client.get(path + "/export?format=html").text
    assert "Google Flights" in exported and "Demo data only" not in exported
    assert client.get(root + "/options").status_code == 409


def test_no_consent_skips_model(client, travel, monkeypatch):
    stub_search(monkeypatch)
    monkeypatch.setattr(llm_planner, "provider_json", lambda *_: pytest.fail("LLM called without consent"))
    result = request_plan(client, travel).raise_for_status().json()
    run = client.get(f"/api/v1/trips/{result['trip_id']}/runs/{result['run_id']}").json()
    assert run["model_calls_count"] == 0


def test_no_flights_is_distinct_from_missing_key(client, travel, monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    assert request_plan(client, travel).json()["error"]["code"] == "FLIGHTS_NOT_CONFIGURED"
    stub_search(monkeypatch, results=[])
    response = request_plan(client, travel)
    assert response.status_code == 422 and response.json()["error"]["code"] == "NO_OUTBOUND_FLIGHTS"
    assert client.get("/api/v1/trips").json() == []


def test_unverifiable_supplier_result(client, travel, monkeypatch):
    stub_search(monkeypatch, results=[flight(date.fromisoformat(travel["start_date"]), destination="HND")])
    assert request_plan(client, travel).json()["error"]["code"] == "UNVERIFIED_FLIGHTS"


def test_model_cannot_invent_offer(client, travel, monkeypatch):
    stub_search(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only")
    monkeypatch.setattr(llm_planner, "provider_json", lambda *_: {
        "choices": [{"finish_reason": "stop", "message": {"content": '{"pair":38,"ideas":[]}'}}]})
    assert request_plan(client, {**travel, "model_consent": True}).json()["error"]["code"] == "INVALID_MODEL_PLAN"
    assert client.get("/api/v1/trips").json() == []


def agent_turn(client, message, context=None, question="", key=None):
    return client.post("/api/v1/flight-itineraries/agent", headers={"Idempotency-Key": key or str(uuid4())},
                       json={"message": message, "timezone": "Asia/Shanghai", "context": context or {},
                             "last_question": question, "model_consent": True})


def test_agent_clarifies_then_plans_and_replays(client, travel, monkeypatch):
    queries = stub_search(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only")
    prompts = []

    def respond(req, provider):
        assert provider == "DeepSeek"
        payload = json.loads(json.loads(req.data)["messages"][1]["content"])
        prompts.append(payload)
        if "pairs" in payload:
            answer = {"pair": 0, "ideas": []}
        elif not payload["known"]["origin"]:
            answer = {k: travel[k] for k in ("origin", "destination", "start_date")}
        else:
            assert payload["known"]["origin"] == travel["origin"]
            assert payload["last_question"] == "When would you like to fly back?"
            answer = {"end_date": travel["end_date"], "preference": "lowest_fare"}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}

    monkeypatch.setattr(llm_planner, "provider_json", respond)
    first = agent_turn(client, "从上海去纽约，" + travel["start_date"] + "出发").raise_for_status().json()
    assert first["kind"] == "clarification" and not queries
    assert client.get("/api/v1/trips").json() == []
    text = travel["end_date"] + "回来，便宜一点"
    key = str(uuid4())
    result = agent_turn(client, text, first["context"], first["question"], key).raise_for_status().json()
    assert result["kind"] == "planned"
    assert agent_turn(client, text, first["context"], first["question"], key).json() == result
    assert len(prompts) == 3 and len(queries) == 2
    run = client.get(f"/api/v1/trips/{result['trip_id']}/runs/{result['run_id']}").json()
    assert run["model_calls_count"] == 2 and run["external_calls_count"] == 2
    assert [q["outbound_date"][0] for q in queries] == [travel["start_date"], travel["end_date"]]


def test_agent_no_matching_budget_preserves_details(client, travel, monkeypatch):
    queries = stub_search(monkeypatch)
    monkeypatch.setattr("app.agent.flight_intent.ask_deepseek",
                        lambda *_: json.dumps({**travel, "fare_limit_cny": 1000, "nonstop_only": True}))
    response = agent_turn(client, "上海到纽约，往返机票总共不超过一千元，只要直飞").raise_for_status().json()
    assert response["kind"] == "clarification" and response["context"]["fare_limit_cny"] == 1000
    assert "round-trip fares" in response["question"] and len(queries) == 2
    assert client.get("/api/v1/trips").json() == []


def test_agent_missing_model_reports_configuration(client, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    response = agent_turn(client, "从上海去纽约")
    assert response.status_code == 503 and response.json()["error"]["code"] == "MODEL_NOT_CONFIGURED"
    assert "DeepSeek is not configured" in response.json()["error"]["message"]


def test_agent_asks_in_english_even_when_model_mirrors_chinese(client, monkeypatch):
    def clarify(instructions, payload):
        assert "question in English" in instructions
        assert payload["message"] == "去纽约"
        return json.dumps({"destination": "New York", "question": "从哪里出发？"})

    monkeypatch.setattr("app.agent.flight_intent.ask_deepseek", clarify)
    result = agent_turn(client, "去纽约").raise_for_status().json()
    assert result["question"] == "Which city or airport are you flying from?"
    assert result["context"]["destination"] == "New York"


def test_agent_long_trip_allows_suggestions_beyond_first_week(client, travel, monkeypatch):
    calls = stub_search(monkeypatch)
    start = date.fromisoformat(travel["start_date"])
    end = start + timedelta(days=60)
    monkeypatch.setattr("app.agent.flight_intent.ask_deepseek",
                        lambda *_: json.dumps({**travel, "end_date": str(end)}))

    def suggest(instructions, payload):
        assert "in English" in instructions
        window = payload["pairs"][0]["free_days"]
        assert window == {"first": str(start + timedelta(days=1)), "last": str(end - timedelta(days=1))}
        return json.dumps({"pair": 0, "ideas": [{"day": window["last"], "activity": "Visit a museum"}]})

    monkeypatch.setattr(llm_planner, "ask_deepseek", suggest)
    result = agent_turn(client, "Fly from Shanghai to New York for two months").raise_for_status().json()
    assert result["kind"] == "planned"
    assert [q["outbound_date"][0] for q in calls] == [str(start), str(end)]
    version = client.get(f"/api/v1/trips/{result['trip_id']}/versions/{result['version_id']}").raise_for_status().json()
    assert version["validation"]["day_ideas"][0]["day"] == str(end - timedelta(days=1))


def test_reversed_dates_skip_search(client, travel, monkeypatch):
    calls = stub_search(monkeypatch)
    result = request_plan(client, {**travel, "start_date": travel["end_date"], "end_date": travel["start_date"]})
    assert result.status_code == 422 and result.json()["error"]["code"] == "TRIP_DATES"
    assert not calls


def test_agent_rejects_suggestion_on_return_day(client, travel, monkeypatch):
    stub_search(monkeypatch)
    monkeypatch.setattr(llm_planner, "ask_deepseek", lambda *_: json.dumps({
        "pair": 0, "ideas": [{"day": travel["end_date"], "activity": "Visit a museum"}]}))
    result = request_plan(client, {**travel, "model_consent": True})
    assert result.status_code == 502 and result.json()["error"]["code"] == "INVALID_MODEL_PLAN"
