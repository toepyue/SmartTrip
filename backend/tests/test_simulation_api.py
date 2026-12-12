"""模拟交接测试（P4，M3，UC-10 / AT-10）。

覆盖：确认后生成一条本地回执且实际扣费为 0、重复点击幂等、未勾选确认、只允许已接受版本、选项与证据校验、登录与归属。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import main
from app.api import versions
from app.db.models import SimulationReceipt


@pytest.fixture
def accepted(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as client:
        client.post("/api/v1/auth/register", json={
            "username": "SimulationOwner", "password": "travel-test-only",
        }).raise_for_status()
        trip_id = client.post(
            "/api/v1/trips", json={"raw_goal": tokyo_examples["create_request"]["raw_goal"]},
        ).raise_for_status().json()["trip_id"]
        input_id = client.post(
            f"/api/v1/trips/{trip_id}/inputs/confirm", json=tokyo_examples["confirm_request"],
        ).raise_for_status().json()["input_version_id"]
        root = f"/api/v1/trips/{trip_id}"
        run = client.post(f"{root}/runs/generate", json={"input_version_id": input_id}).raise_for_status().json()
        version_id = client.get(f"{root}/runs/{run['run_id']}").raise_for_status().json()["version_id"]
        yield client, trip_id, input_id, version_id
    main.app.dependency_overrides.pop(versions.get_clock, None)


def _accept(client, trip_id, version_id, base=None, key="accept"):
    client.post(
        f"/api/v1/trips/{trip_id}/versions/{version_id}/accept",
        json={"base_version_id": base}, headers={"Idempotency-Key": key},
    ).raise_for_status()


def _simulate(client, trip_id, version_id, option="H-07", acknowledged=True, key="sim-1"):
    return client.post(
        f"/api/v1/trips/{trip_id}/simulations",
        json={"version_id": version_id, "option_source_id": option, "acknowledged": acknowledged},
        headers={"Idempotency-Key": key},
    )


def _count(database) -> int:
    with Session(database) as db:
        return db.scalar(select(func.count()).select_from(SimulationReceipt))


def test_confirm_creates_one_receipt_with_zero_charge_and_repeat_is_idempotent(accepted, database):
    client, trip_id, _, version_id = accepted
    _accept(client, trip_id, version_id)

    first = _simulate(client, trip_id, version_id)
    assert first.status_code == 201
    receipt = first.json()
    assert receipt["action_type"] == "simulate_hotel_selection"
    assert receipt["disclosed_amount"] == "1800.00" and receipt["currency"] == "CNY"
    assert receipt["actual_charge"] == "0.00"
    assert receipt["mode"] == "MOCK" and receipt["external_sharing"] == "none"

    again = _simulate(client, trip_id, version_id)
    assert again.status_code == 200
    assert again.json() == receipt
    assert _count(database) == 1

    flight = _simulate(client, trip_id, version_id, option="T-12", key="sim-2")
    assert flight.status_code == 201
    assert flight.json()["action_type"] == "simulate_flight_selection"
    assert flight.json()["disclosed_amount"] == "1800.00"

    reused = _simulate(client, trip_id, version_id, option="T-12", key="sim-1")
    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert _count(database) == 2


def test_requires_acknowledgement_and_accepted_version(accepted, database):
    client, trip_id, _, version_id = accepted

    not_accepted = _simulate(client, trip_id, version_id)
    assert not_accepted.status_code == 409
    assert not_accepted.json()["error"]["code"] == "VERSION_NOT_ACCEPTED"

    _accept(client, trip_id, version_id)
    unticked = _simulate(client, trip_id, version_id, acknowledged=False, key="sim-x")
    assert unticked.status_code == 422
    assert unticked.json()["error"]["code"] == "ACKNOWLEDGEMENT_REQUIRED"
    assert _count(database) == 0


def test_option_must_be_hotel_or_flight_from_this_plan_and_fresh(accepted, database):
    client, trip_id, _, version_id = accepted
    _accept(client, trip_id, version_id)

    for option in ["H-09", "R-09", "FX-BASE"]:
        response = _simulate(client, trip_id, version_id, option=option, key=f"bad-{option}")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_OPTION"

    main.app.dependency_overrides[versions.get_clock] = lambda: datetime(2026, 11, 16, 1, 0, tzinfo=timezone.utc)
    expired = _simulate(client, trip_id, version_id, key="late")
    assert expired.status_code == 422
    assert expired.json()["error"]["code"] == "EVIDENCE_EXPIRED"
    assert _count(database) == 0


def test_simulation_requires_key_login_and_ownership(accepted):
    client, trip_id, _, version_id = accepted
    _accept(client, trip_id, version_id)
    path = f"/api/v1/trips/{trip_id}/simulations"
    body = {"version_id": version_id, "option_source_id": "H-07", "acknowledged": True}

    assert client.post(path, json=body).status_code == 400
    with TestClient(main.app) as anonymous:
        assert anonymous.post(path, json=body, headers={"Idempotency-Key": "a"}).status_code == 401
    with TestClient(main.app) as other:
        other.post("/api/v1/auth/register", json={
            "username": "SimulationStranger", "password": "travel-test-only",
        }).raise_for_status()
        assert other.post(path, json=body, headers={"Idempotency-Key": "b"}).status_code == 404
