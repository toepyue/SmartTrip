"""规划 API 测试（P1，M2）。

覆盖：候选检索、生成 -> 轮询 -> 版本保存、三例终态、账号隔离、
单行程单活跃运行（409 RUN_ACTIVE）与停止语义。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import main
from app.db.models import AgentRun
from app.db.repository import get_version


def _register(client: TestClient, username: str = "PlannerOwner") -> str:
    return client.post("/api/v1/auth/register", json={
        "username": username, "password": "travel-test-only",
    }).raise_for_status().json()["id"]


def _create_and_confirm(client: TestClient, examples: dict, raw_goal: str | None = None) -> tuple[str, str]:
    created = client.post(
        "/api/v1/trips", json={"raw_goal": raw_goal or examples["create_request"]["raw_goal"]},
    ).raise_for_status().json()
    trip_id = created["trip_id"]
    confirmed = client.post(
        f"/api/v1/trips/{trip_id}/inputs/confirm", json=examples["confirm_request"],
    ).raise_for_status().json()
    return trip_id, confirmed["input_version_id"]


@pytest.mark.parametrize(
    "scenario,run_status,validation_status,failure_reason",
    [
        ("baseline", "Completed", "Valid against evidence", None),
        (
            "transfer_conflict",
            "Needs attention",
            "Invalid",
            "Earliest arrival is 10:40; the locked meeting starts at 10:00.",
        ),
        ("missing_fx", "Needs attention", "Needs attention", "Missing the CNY exchange rate."),
    ],
)
def test_generate_poll_and_save_candidate(
    database, tokyo_examples, monkeypatch, scenario, run_status, validation_status, failure_reason,
):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", scenario)
    example = tokyo_examples["cases"][scenario]["version_response"]

    with TestClient(main.app) as client:
        user_id = _register(client, f"Planner{scenario}")
        trip_id, input_id = _create_and_confirm(client, tokyo_examples)
        root = f"/api/v1/trips/{trip_id}"

        started = client.post(f"{root}/runs/generate", json={"input_version_id": input_id})
        assert started.status_code == 202
        queued = started.json()
        assert queued["status"] == "Queued"
        assert queued["version_id"] is None
        assert queued["external_calls_count"] == 0
        assert queued["planner_mode"] == "deterministic_demo"

        run = client.get(f"{root}/runs/{queued['run_id']}").raise_for_status().json()
        assert run["status"] == run_status
        assert run["failure_reason"] == failure_reason
        assert run["external_calls_count"] == 1
        assert run["model_calls_count"] == 0
        assert run["repair_attempts"] == 0
        assert run["estimated_cost_usd"] == "0.00"
        assert run["version_id"] is not None

    with Session(database) as db:
        version = get_version(db, user_id, trip_id, run["version_id"])
    assert version["state"] == "Candidate"
    assert version["validation"]["status"] == validation_status
    assert version["validation"]["reasons"] == example["validation"]["reasons"]
    assert version["validation"]["assumptions"] == example["validation"]["assumptions"]
    assert version["validation"]["input_hash"] == example["validation"]["input_hash"]
    assert version["items"] == example["items"]
    assert version["evidence"] == example["evidence"]
    if scenario == "baseline":
        assert version["validation"]["budget"]["grand_total"] == "4800.00"
        assert version["validation"]["budget"]["headroom"] == "200.00"
    if scenario == "missing_fx":
        assert version["validation"]["budget"]["grand_total"] is None
        assert version["validation"]["budget"]["headroom"] is None


def test_default_fixture_generate_completes_without_case_switch(
    database, tokyo_examples, monkeypatch,
):
    monkeypatch.delenv("SMARTTRIP_DEMO_CASE", raising=False)
    with TestClient(main.app) as client:
        user_id = _register(client, "DefaultFixtureOwner")
        trip_id, input_id = _create_and_confirm(client, tokyo_examples)
        root = f"/api/v1/trips/{trip_id}"
        queued = client.post(
            f"{root}/runs/generate", json={"input_version_id": input_id},
        ).raise_for_status().json()
        run = client.get(f"{root}/runs/{queued['run_id']}").raise_for_status().json()
        assert run["status"] == "Completed"

    with Session(database) as db:
        version = get_version(db, user_id, trip_id, run["version_id"])
    assert version["validation"]["status"] == "Valid against evidence"
    assert version["validation"]["budget"]["grand_total"] == "4800.00"
    assert [item["item_id"] for item in version["items"]] == ["arrival", "E-01"]
    assert [source["source_id"] for source in version["evidence"]] == [
        "T-12", "H-07", "R-09", "R-T99", "FX-BASE",
    ]


def test_replan_switches_to_shorter_commute_and_links_base(database, tokyo_examples):
    with TestClient(main.app) as client:
        user_id = _register(client, "ReplanOwner")
        trip_id, input_id = _create_and_confirm(client, tokyo_examples)
        root = f"/api/v1/trips/{trip_id}"

        base_run = client.post(
            f"{root}/runs/generate", json={"input_version_id": input_id},
        ).raise_for_status().json()
        base = client.get(f"{root}/runs/{base_run['run_id']}").raise_for_status().json()
        base_version_id = base["version_id"]

        replanned = client.post(
            f"{root}/runs/replan",
            json={"base_version_id": base_version_id, "preferences": ["shorter commute"]},
        ).raise_for_status().json()
        assert replanned["status"] == "Queued"
        run = client.get(f"{root}/runs/{replanned['run_id']}").raise_for_status().json()
        assert run["status"] == "Completed"
        assert run["version_id"] is not None and run["version_id"] != base_version_id

    with Session(database) as db:
        new_version = get_version(db, user_id, trip_id, run["version_id"])
    assert new_version["base_version_id"] == base_version_id
    assert new_version["validation"]["budget"]["grand_total"] == "4850.00"
    assert new_version["validation"]["budget"]["headroom"] == "150.00"
    assert [source["source_id"] for source in new_version["evidence"]] == [
        "T-12", "H-09", "R-08", "R-T99", "FX-BASE",
    ]


def test_replan_requires_existing_base_version(database, tokyo_examples):
    with TestClient(main.app) as client:
        _register(client, "ReplanMissingBase")
        trip_id, input_id = _create_and_confirm(client, tokyo_examples)
        root = f"/api/v1/trips/{trip_id}"
        response = client.post(
            f"{root}/runs/replan",
            json={"base_version_id": "00000000-0000-4000-8000-0000000000ff"},
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_options_requires_confirmed_input_and_hides_raw_payload(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as client:
        _register(client, "OptionsOwner")
        created = client.post("/api/v1/trips", json=tokyo_examples["create_request"]).raise_for_status().json()
        trip_id = created["trip_id"]
        root = f"/api/v1/trips/{trip_id}"

        missing = client.get(f"{root}/options")
        assert missing.status_code == 409
        assert missing.json()["error"]["code"] == "INPUT_NOT_CONFIRMED"

        client.post(f"{root}/inputs/confirm", json=tokyo_examples["confirm_request"]).raise_for_status()
        options = client.get(f"{root}/options").raise_for_status().json()
        assert [item["source_id"] for item in options["transport"]] == ["T-12"]
        assert [item["source_id"] for item in options["fx_rates"]] == ["FX-BASE", "FX-01"]
        assert all("raw" not in item for item in options["transport"])


def test_run_is_scoped_to_account(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as owner, TestClient(main.app) as other:
        _register(owner, "RunOwner")
        _register(other, "RunStranger")
        trip_id, input_id = _create_and_confirm(owner, tokyo_examples)
        run = owner.post(
            f"/api/v1/trips/{trip_id}/runs/generate", json={"input_version_id": input_id},
        ).raise_for_status().json()

        assert other.get(f"/api/v1/trips/{trip_id}/runs/{run['run_id']}").status_code == 404
        assert other.post(f"/api/v1/trips/{trip_id}/runs/{run['run_id']}/stop").status_code == 404
        assert other.get(f"/api/v1/trips/{trip_id}/options").status_code == 404


def test_second_active_run_returns_409(database, tokyo_examples):
    with TestClient(main.app) as client:
        _register(client, "BusyOwner")
        trip_id, first_input = _create_and_confirm(client, tokyo_examples)
        # 重新确认输入后，旧运行仍属同一行程，必须继续阻止新运行。
        second = client.post(
            f"/api/v1/trips/{trip_id}/inputs/confirm",
            json={**tokyo_examples["confirm_request"], "budget_amount": "5100.00"},
        ).raise_for_status().json()
        with Session(database) as db:
            db.add(AgentRun(trip_id=trip_id, input_version_id=first_input, status="Running"))
            db.commit()
        response = client.post(
            f"/api/v1/trips/{trip_id}/runs/generate",
            json={"input_version_id": second["input_version_id"]},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "RUN_ACTIVE"


def test_stop_is_idempotent_and_leaves_terminal_runs_unchanged(database, tokyo_examples):
    with TestClient(main.app) as client:
        _register(client, "StopOwner")
        trip_id, input_id = _create_and_confirm(client, tokyo_examples)
        root = f"/api/v1/trips/{trip_id}"
        with Session(database) as db:
            running = AgentRun(trip_id=trip_id, input_version_id=input_id, status="Running")
            completed = AgentRun(trip_id=trip_id, input_version_id=input_id, status="Completed")
            db.add_all([running, completed])
            db.commit()
            running_id, completed_id = running.id, completed.id

        stopped = client.post(f"{root}/runs/{running_id}/stop").raise_for_status().json()
        assert stopped["status"] == "Canceled"
        assert client.get(f"{root}/runs/{running_id}").json()["status"] == "Canceled"
        assert client.post(f"{root}/runs/{running_id}/stop").json()["status"] == "Canceled"

        done = client.post(f"{root}/runs/{completed_id}/stop").raise_for_status().json()
        assert done["status"] == "Completed"


def test_stale_input_version_returns_409(database, tokyo_examples):
    with TestClient(main.app) as client:
        _register(client, "StaleInputOwner")
        trip_id, _ = _create_and_confirm(client, tokyo_examples)
        with Session(database) as db:
            from app.db.models import TripInputVersion
            stale = db.query(TripInputVersion).filter_by(trip_id=trip_id).one().id
        # 再确认一次，旧版本 ID 不再对应当前输入
        client.post(
            f"/api/v1/trips/{trip_id}/inputs/confirm", json=tokyo_examples["confirm_request"],
        ).raise_for_status()
        response = client.post(
            f"/api/v1/trips/{trip_id}/runs/generate", json={"input_version_id": stale},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "INPUT_VERSION_CONFLICT"

def test_unmatched_dates_return_actionable_error_before_run(database, tokyo_examples):
    inputs = dict(tokyo_examples["confirm_request"], start_date="2026-12-16",
                  end_date="2026-12-18", fixed_events=[])
    with TestClient(main.app) as client:
        _register(client)
        trip, input_id = _create_and_confirm(client, dict(tokyo_examples, confirm_request=inputs))
        root = f"/api/v1/trips/{trip}"
        assert client.get(f"{root}/options").raise_for_status().json()["transport"] == []
        response = client.post(f"{root}/runs/generate", json={"input_version_id": input_id})
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "NO_MATCHING_FLIGHTS"
        assert "2026-12-16 to 2026-12-18" in error["message"]
        assert client.get(f"{root}/versions").raise_for_status().json()["versions"] == []
    with Session(database) as db:
        assert db.query(AgentRun).filter_by(trip_id=trip).count() == 0
