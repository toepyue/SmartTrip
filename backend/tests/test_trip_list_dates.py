"""My trips 列表的行程日期（P4）。

覆盖：未确认输入时日期为空；按最新确认的输入显示日期；已接受方案时以其对应输入的日期为准。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client(database, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as c:
        c.post("/api/v1/auth/register", json={
            "username": "DatesOwner", "password": "travel-test-only",
        }).raise_for_status()
        yield c


def _dates(client: TestClient, trip_id: str) -> tuple[str | None, str | None]:
    item = next(t for t in client.get("/api/v1/trips").raise_for_status().json() if t["id"] == trip_id)
    assert client.get(f"/api/v1/trips/{trip_id}").json() == item
    return item["start_date"], item["end_date"]


def _create(client: TestClient, examples: dict) -> str:
    return client.post(
        "/api/v1/trips", json={"raw_goal": examples["create_request"]["raw_goal"]},
    ).raise_for_status().json()["trip_id"]


def _confirm(client: TestClient, trip_id: str, body: dict) -> str:
    return client.post(
        f"/api/v1/trips/{trip_id}/inputs/confirm", json=body,
    ).raise_for_status().json()["input_version_id"]


def test_unconfirmed_trip_has_no_dates(client, tokyo_examples):
    trip_id = _create(client, tokyo_examples)
    assert _dates(client, trip_id) == (None, None)


def test_dates_follow_latest_confirmed_input(client, tokyo_examples):
    trip_id = _create(client, tokyo_examples)
    _confirm(client, trip_id, tokyo_examples["confirm_request"])
    assert _dates(client, trip_id) == ("2026-11-16", "2026-11-18")

    _confirm(client, trip_id, {**tokyo_examples["confirm_request"], "end_date": "2026-11-17"})
    assert _dates(client, trip_id) == ("2026-11-16", "2026-11-17")


def test_accepted_plan_dates_take_priority(client, tokyo_examples):
    trip_id = _create(client, tokyo_examples)
    input_id = _confirm(client, trip_id, tokyo_examples["confirm_request"])
    root = f"/api/v1/trips/{trip_id}"
    run = client.post(f"{root}/runs/generate", json={"input_version_id": input_id}).raise_for_status().json()
    version_id = client.get(f"{root}/runs/{run['run_id']}").raise_for_status().json()["version_id"]
    client.post(
        f"{root}/versions/{version_id}/accept", json={"base_version_id": None}, headers={"Idempotency-Key": "dates-1"},
    ).raise_for_status()

    _confirm(client, trip_id, {**tokyo_examples["confirm_request"], "end_date": "2026-11-17"})
    assert _dates(client, trip_id) == ("2026-11-16", "2026-11-18")
