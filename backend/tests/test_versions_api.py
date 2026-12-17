"""版本读取接口测试（P4，M2）。

覆盖：本人读回刚生成的候选版本、未登录 401、跨账号 404、不存在的版本 404。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main


def _register(client: TestClient, username: str) -> None:
    client.post("/api/v1/auth/register", json={
        "username": username, "password": "travel-test-only",
    }).raise_for_status()


def _generate(client: TestClient, examples: dict) -> tuple[str, str]:
    """创建并确认东京行程，跑完一次规划，返回 (trip_id, version_id)。"""
    trip_id = client.post(
        "/api/v1/trips", json={"raw_goal": examples["create_request"]["raw_goal"]},
    ).raise_for_status().json()["trip_id"]
    input_id = client.post(
        f"/api/v1/trips/{trip_id}/inputs/confirm", json=examples["confirm_request"],
    ).raise_for_status().json()["input_version_id"]
    root = f"/api/v1/trips/{trip_id}"
    run = client.post(f"{root}/runs/generate", json={"input_version_id": input_id}).raise_for_status().json()
    run = client.get(f"{root}/runs/{run['run_id']}").raise_for_status().json()
    assert run["version_id"] is not None
    return trip_id, run["version_id"]


@pytest.mark.parametrize("scenario", ["baseline", "transfer_conflict", "missing_fx"])
def test_owner_reads_version_matching_example(database, tokyo_examples, monkeypatch, scenario):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", scenario)
    expected = tokyo_examples["cases"][scenario]["version_response"]

    with TestClient(main.app) as client:
        _register(client, f"VersionOwner{scenario}")
        trip_id, version_id = _generate(client, tokyo_examples)
        response = client.get(f"/api/v1/trips/{trip_id}/versions/{version_id}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == set(expected)
    assert body["trip_id"] == trip_id and body["version_id"] == version_id
    assert body["state"] == "Candidate"
    assert body["validation"]["status"] == expected["validation"]["status"]
    assert body["validation"]["reasons"] == expected["validation"]["reasons"]
    assert body["validation"]["budget"] == expected["validation"]["budget"]
    assert [i["item_id"] for i in body["items"]] == [i["item_id"] for i in expected["items"]]
    assert [s["source_id"] for s in body["evidence"]] == [s["source_id"] for s in expected["evidence"]]


def test_plan_again_uses_original_input(database, tokyo_examples):
    with TestClient(main.app) as client:
        _register(client, "PlanAgainOwner")
        trip_id, version_id = _generate(client, tokyo_examples)
        root = f"/api/v1/trips/{trip_id}"
        path = f"{root}/versions/{version_id}/input"
        original = client.get(f"{root}/inputs/current").raise_for_status().json()
        changed = {**tokyo_examples["confirm_request"], "budget_amount": "9900.00", "fixed_events": []}
        client.post(f"{root}/inputs/confirm", json=changed).raise_for_status()
        assert client.get(path).raise_for_status().json() == {
            **original, "raw_goal": tokyo_examples["create_request"]["raw_goal"],
        }
        assert client.get(f"{root}/inputs/current").json()["budget_amount"] == "9900.00"
        assert client.get(f"{root}/versions/missing/input").status_code == 404
        client.post("/api/v1/auth/logout").raise_for_status()
        assert client.get(path).status_code == 401
        _register(client, "PlanAgainOther")
        assert client.get(path).status_code == 404


def test_version_requires_login_and_ownership(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as owner:
        _register(owner, "VersionOwner")
        trip_id, version_id = _generate(owner, tokyo_examples)
        path = f"/api/v1/trips/{trip_id}/versions/{version_id}"

        missing = owner.get(f"/api/v1/trips/{trip_id}/versions/00000000-0000-4000-8000-000000000999")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "NOT_FOUND"

    with TestClient(main.app) as anonymous:
        response = anonymous.get(path)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "AUTH_REQUIRED"

    with TestClient(main.app) as other:
        _register(other, "VersionStranger")
        response = other.get(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_list_versions_newest_first(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as client:
        _register(client, "VersionLister")
        trip_id, first = _generate(client, tokyo_examples)

        empty_trip = client.post(
            "/api/v1/trips", json={"raw_goal": tokyo_examples["create_request"]["raw_goal"]},
        ).raise_for_status().json()["trip_id"]
        assert client.get(f"/api/v1/trips/{empty_trip}/versions").json()["versions"] == []

        monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "transfer_conflict")
        root = f"/api/v1/trips/{trip_id}"
        input_id = client.get(f"{root}/versions/{first}").json()["input_version_id"]
        run = client.post(f"{root}/runs/generate", json={"input_version_id": input_id}).raise_for_status().json()
        second = client.get(f"{root}/runs/{run['run_id']}").raise_for_status().json()["version_id"]

        response = client.get(f"{root}/versions")

    assert response.status_code == 200
    body = response.json()
    assert body["trip_id"] == trip_id
    assert body["current_accepted_version_id"] is None
    assert [v["version_id"] for v in body["versions"]] == [second, first]
    assert [v["version_num"] for v in body["versions"]] == [2, 1]
    assert [v["validation_status"] for v in body["versions"]] == ["Invalid", "Valid against evidence"]
    assert all(v["state"] == "Candidate" for v in body["versions"])
    assert all(v["created_at"].endswith("Z") for v in body["versions"])


def test_list_versions_requires_login_and_ownership(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as owner:
        _register(owner, "ListOwner")
        trip_id, _ = _generate(owner, tokyo_examples)
    with TestClient(main.app) as anonymous:
        assert anonymous.get(f"/api/v1/trips/{trip_id}/versions").status_code == 401
    with TestClient(main.app) as other:
        _register(other, "ListStranger")
        response = other.get(f"/api/v1/trips/{trip_id}/versions")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"
