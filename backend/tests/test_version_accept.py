"""版本接受与拒绝测试（P4，M3，UC-08 / BR-06 / AT-08）。

覆盖：只接受有效版本、乐观锁 409、幂等重复提交、证据过期拒绝、输入已变更、拒绝不影响已接受版本。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import main
from app.api import versions

KEY = {"Idempotency-Key": "accept-1"}


@pytest.fixture
def client(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as c:
        c.post("/api/v1/auth/register", json={
            "username": "AcceptOwner", "password": "travel-test-only",
        }).raise_for_status()
        yield c
    main.app.dependency_overrides.pop(versions.get_clock, None)


def _trip(client: TestClient, examples: dict) -> tuple[str, str]:
    trip_id = client.post(
        "/api/v1/trips", json={"raw_goal": examples["create_request"]["raw_goal"]},
    ).raise_for_status().json()["trip_id"]
    input_id = client.post(
        f"/api/v1/trips/{trip_id}/inputs/confirm", json=examples["confirm_request"],
    ).raise_for_status().json()["input_version_id"]
    return trip_id, input_id


def _plan(client: TestClient, trip_id: str, input_id: str) -> str:
    root = f"/api/v1/trips/{trip_id}"
    run = client.post(f"{root}/runs/generate", json={"input_version_id": input_id}).raise_for_status().json()
    return client.get(f"{root}/runs/{run['run_id']}").raise_for_status().json()["version_id"]


def _accept(client, trip_id, version_id, base=None, key=KEY):
    return client.post(
        f"/api/v1/trips/{trip_id}/versions/{version_id}/accept", json={"base_version_id": base}, headers=key,
    )


def _list(client, trip_id):
    return client.get(f"/api/v1/trips/{trip_id}/versions").raise_for_status().json()


def test_accept_valid_version_and_repeat_is_idempotent(client, tokyo_examples):
    trip_id, input_id = _trip(client, tokyo_examples)
    v1 = _plan(client, trip_id, input_id)

    first = _accept(client, trip_id, v1)
    assert first.status_code == 200
    assert first.json()["state"] == "Accepted"
    assert _list(client, trip_id)["current_accepted_version_id"] == v1

    again = _accept(client, trip_id, v1)
    assert again.status_code == 200
    assert again.json() == first.json()

    v2 = _plan(client, trip_id, input_id)
    reused = _accept(client, trip_id, v2, base=v1)
    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert _list(client, trip_id)["current_accepted_version_id"] == v1


def test_optimistic_lock_conflict_and_switch_to_new_version(client, tokyo_examples):
    trip_id, input_id = _trip(client, tokyo_examples)
    v1 = _plan(client, trip_id, input_id)
    v2 = _plan(client, trip_id, input_id)
    assert _accept(client, trip_id, v1, key={"Idempotency-Key": "tab-a"}).status_code == 200

    stale = _accept(client, trip_id, v2, base=None, key={"Idempotency-Key": "tab-b"})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
    assert _list(client, trip_id)["current_accepted_version_id"] == v1

    fresh = _accept(client, trip_id, v2, base=v1, key={"Idempotency-Key": "tab-b-retry"})
    assert fresh.status_code == 200
    listed = _list(client, trip_id)
    assert listed["current_accepted_version_id"] == v2
    assert {v["version_id"]: v["state"] for v in listed["versions"]} == {v2: "Accepted", v1: "Historical"}


def test_only_valid_versions_can_be_accepted(client, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "transfer_conflict")
    trip_id, input_id = _trip(client, tokyo_examples)
    invalid = _plan(client, trip_id, input_id)

    response = _accept(client, trip_id, invalid)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "NOT_VALID"
    assert _list(client, trip_id)["current_accepted_version_id"] is None


def test_expired_evidence_blocks_accept(client, tokyo_examples):
    trip_id, input_id = _trip(client, tokyo_examples)
    v1 = _plan(client, trip_id, input_id)
    main.app.dependency_overrides[versions.get_clock] = lambda: datetime(2026, 11, 16, 1, 0, tzinfo=timezone.utc)

    response = _accept(client, trip_id, v1)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "EVIDENCE_EXPIRED"
    assert "T-12" in response.json()["error"]["message"]
    assert _list(client, trip_id)["versions"][0]["state"] == "Candidate"


def test_changed_inputs_block_accept(client, tokyo_examples):
    trip_id, input_id = _trip(client, tokyo_examples)
    v1 = _plan(client, trip_id, input_id)
    client.post(
        f"/api/v1/trips/{trip_id}/inputs/confirm", json=tokyo_examples["confirm_request"],
    ).raise_for_status()

    response = _accept(client, trip_id, v1)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INPUT_VERSION_CONFLICT"


def test_reject_keeps_accepted_version(client, tokyo_examples):
    trip_id, input_id = _trip(client, tokyo_examples)
    v1 = _plan(client, trip_id, input_id)
    v2 = _plan(client, trip_id, input_id)
    _accept(client, trip_id, v1).raise_for_status()

    rejected = client.post(f"/api/v1/trips/{trip_id}/versions/{v2}/reject")
    assert rejected.status_code == 200
    assert rejected.json()["state"] == "Rejected"
    assert client.post(f"/api/v1/trips/{trip_id}/versions/{v2}/reject").json()["state"] == "Rejected"
    assert _list(client, trip_id)["current_accepted_version_id"] == v1

    not_candidate = client.post(f"/api/v1/trips/{trip_id}/versions/{v1}/reject")
    assert not_candidate.status_code == 409
    assert not_candidate.json()["error"]["code"] == "VERSION_NOT_CANDIDATE"
    again = _accept(client, trip_id, v2, base=v1, key={"Idempotency-Key": "late"})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "VERSION_NOT_CANDIDATE"


def test_accept_requires_key_login_and_ownership(client, tokyo_examples):
    trip_id, input_id = _trip(client, tokyo_examples)
    v1 = _plan(client, trip_id, input_id)
    path = f"/api/v1/trips/{trip_id}/versions/{v1}/accept"

    missing_key = client.post(path, json={"base_version_id": None})
    assert missing_key.status_code == 400
    assert missing_key.json()["error"]["code"] == "INVALID_INPUT"

    with TestClient(main.app) as anonymous:
        assert anonymous.post(path, json={"base_version_id": None}, headers=KEY).status_code == 401
    with TestClient(main.app) as other:
        other.post("/api/v1/auth/register", json={
            "username": "AcceptStranger", "password": "travel-test-only",
        }).raise_for_status()
        response = other.post(path, json={"base_version_id": None}, headers=KEY)
        assert response.status_code == 404
