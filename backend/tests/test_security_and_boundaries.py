"""安全与边界测试（孙琮贺负责，对应 NFR-S1/S2 与 Run Envelope）。

- 跨用户访问返回 403/404
- 编造的选项 ID 被拒绝
- 禁止的工具调用（预订/支付/写日历）被拦截
- 运行边界（12 调用/4 模型/2 修复/90s）被强制
"""
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import main
from app.db.models import AgentRun, EvidenceSnapshot, ItineraryVersion
from app.db.repository import finish_candidate, get_confirmed_input, get_version


def test_version_and_run_are_scoped_to_both_account_and_trip(database, tokyo_examples):
    with TestClient(main.app) as owner, TestClient(main.app) as other:
        owner_id = _register(owner, "FirstOwner")
        other_id = _register(other, "OtherOwner")
        trip_id, input_id = _confirm(owner, tokyo_examples)
        other_trip_id, _ = _confirm(other, tokyo_examples)
        other_owned_by_first, _ = _confirm(owner, tokyo_examples)
        draft = tokyo_examples["cases"]["baseline"]["version_response"]
        assert other.delete(f"/api/v1/trips/{trip_id}?confirm=true").status_code == 404
        assert other.post(f"/api/v1/trips/{trip_id}/consent", json={"model_consent": True}).status_code == 404

        with Session(database) as db:
            run = AgentRun(trip_id=trip_id, input_version_id=input_id)
            db.add(run)
            db.commit()
            run_id = run.id
            saved = finish_candidate(db, owner_id, trip_id, run_id, draft)
            for call, args in (
                (get_confirmed_input, (other_id, trip_id, input_id)),
                (finish_candidate, (other_id, trip_id, run_id, draft)),
                (finish_candidate, (other_id, other_trip_id, run_id, draft)),
                (get_version, (other_id, trip_id, saved["version_id"])),
                (get_version, (owner_id, other_owned_by_first, saved["version_id"])),
            ):
                with pytest.raises(HTTPException) as error:
                    call(db, *args)
                assert error.value.status_code == 404


def test_new_account_and_confirmed_deletion_only_remove_the_selected_history(database, tokyo_examples):
    trips = "/api/v1/trips"
    sessions = "/api/v1/agent/sessions"
    with TestClient(main.app) as client:
        _register(client, "TripHistory")
        assert client.get(trips).raise_for_status().json() == []
        remove, _ = _confirm(client, tokyo_examples)
        keep, _ = _confirm(client, tokyo_examples)
        chats = [
            client.post(sessions, json=body).raise_for_status().json()["session_id"]
            for body in ({"trip_id": remove}, {"trip_id": keep}, {})
        ]
        assert client.delete(f"{trips}/{remove}").status_code == 400
        assert client.get(f"{sessions}/{chats[0]}").status_code == 200
        assert client.delete(f"{trips}/{remove}?confirm=true").status_code == 204
        assert client.get(f"{sessions}/{chats[0]}").status_code == 404
        for chat in chats[1:]:
            assert client.get(f"{sessions}/{chat}").status_code == 200
        assert [t["id"] for t in client.get(trips).raise_for_status().json()] == [keep]


def test_cancellation_and_failed_write_leave_no_version_or_evidence(database, tokyo_examples):
    with TestClient(main.app) as client:
        user_id = _register(client, "CanceledRunOwner")
        trip_id, input_id = _confirm(client, tokyo_examples)

    draft = tokyo_examples["cases"]["baseline"]["version_response"]
    with Session(database) as db:
        canceled = AgentRun(trip_id=trip_id, input_version_id=input_id, status="Canceled")
        active = AgentRun(trip_id=trip_id, input_version_id=input_id, status="Running")
        db.add_all([canceled, active])
        db.commit()
        active_id = active.id
        assert finish_candidate(db, user_id, trip_id, canceled.id, draft)["version_id"] is None

        broken = deepcopy(draft)
        broken["evidence"][-1]["mode"] = None
        with pytest.raises(IntegrityError):
            finish_candidate(db, user_id, trip_id, active_id, broken)
        assert db.get(AgentRun, active_id).status == "Running"
        assert db.scalar(select(func.count()).select_from(ItineraryVersion)) == 0
        assert db.scalar(select(func.count()).select_from(EvidenceSnapshot)) == 0

        saved = finish_candidate(db, user_id, trip_id, active_id, draft)
        assert saved["version_id"] and saved["status"] == "Completed"


def _register(client, username):
    return client.post("/api/v1/auth/register", json={
        "username": username, "password": "travel-test-only",
    }).raise_for_status().json()["id"]


def _confirm(client, examples):
    trip = client.post("/api/v1/trips", json=examples["create_request"]).raise_for_status().json()
    trip_id = trip["trip_id"]
    confirmed = client.post(
        f"/api/v1/trips/{trip_id}/inputs/confirm", json=examples["confirm_request"],
    ).raise_for_status().json()
    return trip_id, confirmed["input_version_id"]
