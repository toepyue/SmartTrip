"""验收测试 AT-01 ~ AT-12（孙琮贺负责编写，联调阶段跑通）。

每个用例对应 SRS 5.3 的验收标准。依赖后端各层就绪后逐个实现。
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app import main
from app.api.trip_inputs import tokyo_fixture
from app.config import settings
from app.db.database import initialize_database
from app.db.models import AgentRun, AuditLog, EvidenceSnapshot, ItineraryVersion, SimulationReceipt, TripInputVersion
from app.db.repository import finish_candidate, get_confirmed_input, get_version


@pytest.fixture
def trip(database, tokyo_examples):
    with TestClient(main.app) as client:
        user = client.post("/api/v1/auth/register", json={
            "username": "TestTraveller", "password": "travel-test-only",
        }).raise_for_status().json()
        response = client.post("/api/v1/trips", json=tokyo_examples["create_request"])
        assert response.status_code == 201
        yield client, user["id"], response.json()


def test_at01_draft_confirm_and_reconfirm(trip, database, tokyo_examples):
    client, user_id, created = trip
    trip_id = str(UUID(created["trip_id"]))
    assert created == {**tokyo_examples["create_response"], "trip_id": trip_id}
    path = f"/api/v1/trips/{trip_id}/inputs"
    assert client.get(f"{path}/current").json()["error"]["code"] == "INPUT_NOT_CONFIRMED"
    with Session(database) as db:
        assert db.scalar(select(func.count()).select_from(TripInputVersion)) == 0

    confirm = tokyo_examples["confirm_request"]
    bad = client.post(f"{path}/confirm", json={**confirm, "end_date": "2026-11-23"})
    assert bad.status_code == 400 and bad.json()["error"]["field"] == "end_date"
    bad_zone = client.post(f"{path}/confirm", json={**confirm, "timezone": "Tokyo"})
    assert bad_zone.status_code == 400 and bad_zone.json()["error"]["field"] == "timezone"
    unlocked = [dict(confirm["fixed_events"][0], locked=False)]
    assert client.post(f"{path}/confirm", json={**confirm, "fixed_events": unlocked}).status_code == 400

    first = client.post(f"{path}/confirm", json=confirm).raise_for_status().json()
    first_id = first["input_version_id"]
    assert first == {**tokyo_examples["confirm_response"], "trip_id": trip_id, "input_version_id": first_id}
    assert client.get(f"{path}/current").json() == {**confirm, **first}

    second = client.post(f"{path}/confirm", json={**confirm, "budget_amount": "5100.00"}).raise_for_status().json()
    assert second["version_num"] == 2 and second["input_version_id"] != first_id
    with Session(database) as db:
        assert db.get(TripInputVersion, first_id).budget_amount == "5000.00"
        assert db.get(TripInputVersion, first_id).raw_goal == tokyo_examples["create_request"]["raw_goal"]
        with pytest.raises(HTTPException) as error:
            get_confirmed_input(db, user_id, trip_id, first_id)
        assert error.value.status_code == 409
        assert error.value.detail["code"] == "INPUT_VERSION_CONFLICT"


def test_at01_draft_overrides_and_ambiguous_destination(trip):
    client, _, _ = trip
    response = client.post("/api/v1/trips", json={
        "raw_goal": "Travel to Tokyo or Osaka from Shanghai, CNY 5000.",
    }).raise_for_status().json()
    assert "destination" in response["missing_fields"]
    override = client.post("/api/v1/trips", json={
        "raw_goal": "Travel to Tokyo, CNY 5000.",
        "draft": {"destination": "Osaka", "budget_amount": "4200.00"},
    }).raise_for_status().json()["draft"]
    assert override["destination"] == "Osaka"
    assert override["timezone"] is None
    assert override["budget_amount"] == "4200.00"

    structured = client.post("/api/v1/trips", json={
        "raw_goal": " ", "draft": {"destination": "Tokyo"},
    })
    assert structured.status_code == 201
    assert structured.json()["draft"]["destination"] == "Tokyo"
    assert client.post("/api/v1/trips", json={"raw_goal": " "}).status_code == 400


def test_at02_calendar_revocation_and_at11_cascade(trip, database, tokyo_examples):
    client, user_id, created = trip
    trip_id = created["trip_id"]
    path = f"/api/v1/trips/{trip_id}"
    confirmed = client.post(f"{path}/inputs/confirm", json=tokyo_examples["confirm_request"]).raise_for_status().json()
    grant = client.post(f"{path}/consent", json={"calendar_consent": True, "model_consent": True})
    assert [slot["source_id"] for slot in grant.raise_for_status().json()["busy_slots"]] == ["CAL-01"]
    revoked = client.post(f"{path}/consent", json={"calendar_consent": False, "model_consent": False})
    assert revoked.raise_for_status().json() == {
        "trip_id": trip_id, "calendar_consent": False, "model_consent": False, "busy_slots": [],
    }
    assert client.get(f"{path}/inputs/current").json()["fixed_events"] == tokyo_examples["confirm_request"]["fixed_events"]
    assert client.delete(path).status_code == 400

    with Session(database) as db:
        run = AgentRun(trip_id=trip_id, input_version_id=confirmed["input_version_id"])
        db.add(run)
        db.commit()
        draft = tokyo_examples["cases"]["baseline"]["version_response"]
        saved = finish_candidate(db, user_id, trip_id, run.id, draft)
        db.add(SimulationReceipt(
            trip_id=trip_id, itinerary_version_id=saved["version_id"], idempotency_key="test-receipt",
            option_source_id="H-07", disclosed_amount="1800.00", currency="CNY",
            action_type="simulate_hotel_selection", acknowledged=True,
        ))
        db.commit()

    assert client.delete(f"{path}?confirm=true").status_code == 204
    assert client.get(path).status_code == 404
    with Session(database) as db:
        for model in (TripInputVersion, AgentRun, ItineraryVersion, EvidenceSnapshot, SimulationReceipt, AuditLog):
            assert db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize("scenario", ["baseline", "transfer_conflict", "missing_fx"])
def test_at06_version_snapshot_and_retry(trip, database, tokyo_examples, scenario):
    client, user_id, created = trip
    trip_id = created["trip_id"]
    path = f"/api/v1/trips/{trip_id}/inputs/confirm"
    confirmed = client.post(path, json=tokyo_examples["confirm_request"]).raise_for_status().json()
    case = tokyo_examples["cases"][scenario]
    first_draft = {key: case["version_response"][key] for key in ("items", "validation", "evidence")}
    with Session(database) as db:
        first = AgentRun(trip_id=trip_id, input_version_id=confirmed["input_version_id"], status="Running")
        db.add(first)
        db.commit()
        first_id = first.id

    def finish():
        with Session(database) as db:
            return finish_candidate(db, user_id, trip_id, first_id, first_draft)

    with ThreadPoolExecutor(max_workers=2) as workers:
        saved, duplicate = list(workers.map(lambda _: finish(), range(2)))
    assert saved == duplicate
    assert saved["status"] == case["terminal_run"]["status"]
    version_id = saved["version_id"]
    assert version_id is not None

    with Session(database) as db:
        original = get_version(db, user_id, trip_id, version_id)
        assert original == {
            **first_draft, "trip_id": trip_id, "version_id": version_id,
            "input_version_id": confirmed["input_version_id"], "base_version_id": None,
            "version_num": 1, "state": "Candidate",
        }
        second = AgentRun(trip_id=trip_id, input_version_id=confirmed["input_version_id"], status="Running")
        db.add(second)
        db.commit()
        changed = deepcopy(first_draft)
        changed["evidence"][0]["payload"]["price"] = "1900.00"
        newer = finish_candidate(db, user_id, trip_id, second.id, changed)
        newer_version = get_version(db, user_id, trip_id, newer["version_id"])
        assert newer_version["version_num"] == original["version_num"] + 1
        assert newer_version["evidence"] == changed["evidence"]
        assert get_version(db, user_id, trip_id, version_id) == original
        assert len(db.scalars(select(ItineraryVersion)).all()) == 2


def test_tokyo_source_values_match_shared_scenarios(tokyo_examples):
    fixture = tokyo_fixture()
    assert fixture["meta"]["observed_at_baseline"] == tokyo_examples["clock_utc"]
    alternate_flight = next(item for item in fixture["transport"] if item["source_id"] == "T-15")
    assert alternate_flight["depart_utc"] is None
    assert alternate_flight["arrive_utc"] is None
    raw_rates = {(rate["from"], rate["to"]): rate for rate in fixture["fx_rates"]}
    raw_base_rate = raw_rates[("CNY", "CNY")]
    assert raw_base_rate["source_id"] == "FX-01"
    expected_fx_options = {
        "FX-BASE": {**raw_base_rate, "source_id": "FX-BASE"},
        "FX-01": raw_rates[("JPY", "CNY")],
    }
    lifetimes = {
        "transport": timedelta(minutes=settings.ttl_transport_minutes),
        "lodging": timedelta(minutes=settings.ttl_lodging_minutes),
        "routes": timedelta(minutes=settings.ttl_route_minutes),
        "fx_rates": timedelta(hours=settings.ttl_fx_hours),
    }
    expected = {"baseline": ["T-12"], "transfer_conflict": ["T-99"], "missing_fx": ["T-12"]}
    for name, transport_ids in expected.items():
        case = tokyo_examples["cases"][name]
        options = case["options"]
        assert [entry["source_id"] for entry in options["transport"]] == transport_ids
        assert any(rate["from"] == "CNY" for rate in options["fx_rates"]) == (name != "missing_fx")
        assert options["budget_defaults"] == fixture["budget_defaults"]
        base_payloads = [
            evidence["payload"] for evidence in case["version_response"]["evidence"]
            if evidence["source_id"] == "FX-BASE"
        ]
        assert base_payloads == ([] if name == "missing_fx" else [raw_base_rate])
        for category, lifetime in lifetimes.items():
            sources = (
                expected_fx_options if category == "fx_rates"
                else {entry["source_id"]: entry for entry in fixture[category]}
            )
            for option in options[category]:
                for key in option.keys() - {"mode", "observed_at", "expires_at"}:
                    assert option[key] == sources[option["source_id"]][key]
                assert option["mode"] == "MOCK"
                assert option["observed_at"] == tokyo_examples["clock_utc"]
                assert datetime.fromisoformat(option["expires_at"]) - datetime.fromisoformat(
                    option["observed_at"]
                ) == lifetime


def test_database_upgrade_keeps_existing_rows(database):
    with database.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT)")
        connection.exec_driver_sql("CREATE TABLE trips (id TEXT PRIMARY KEY, title TEXT)")
        connection.exec_driver_sql("INSERT INTO trips VALUES ('existing', 'Existing trip')")
    initialize_database(database)
    initialize_database(database)
    assert len(inspect(database).get_table_names()) == 9
    with database.connect() as connection:
        assert connection.exec_driver_sql("SELECT title, raw_goal FROM trips").one() == ("Existing trip", None)
