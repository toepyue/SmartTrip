import secrets
import time

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import main
from app.api.deps import COOKIE_NAME, session_digest
from app.db.models import LoginSession, User

AUTH = "/api/v1/auth"


def test_registration_login_and_session_lifecycle(database):
    credentials = {"username": "上海旅行者", "password": secrets.token_urlsafe(20)}
    with TestClient(main.app) as client:
        assert client.get(f"{AUTH}/me").status_code == 401
        response = client.post(f"{AUTH}/register", json=credentials)
        assert response.status_code == 201
        identity = response.json()
        assert set(identity) == {"id", "username"}
        assert identity["username"] == credentials["username"]
        assert "HttpOnly" in response.headers["set-cookie"]
        token = client.cookies[COOKIE_NAME]
        assert client.get(f"{AUTH}/me").json() == identity
        with Session(database) as db:
            stored = db.get(User, identity["id"]).password_hash
            assert stored.startswith("scrypt:") and credentials["password"] not in stored
            assert db.get(LoginSession, session_digest(token)).user_id == identity["id"]
        assert client.post(f"{AUTH}/logout").status_code == 204
        assert client.get(f"{AUTH}/me").status_code == 401
        with Session(database) as db:
            assert db.get(LoginSession, session_digest(token)) is None

    with TestClient(main.app) as other_device:
        assert other_device.post(f"{AUTH}/login", json={**credentials, "password": "not the password"}).status_code == 401
        assert other_device.post(f"{AUTH}/login", json=credentials).json() == identity
        with Session(database) as db:
            session = db.get(LoginSession, session_digest(other_device.cookies[COOKIE_NAME]))
            session.expires_at = int(time.time()) - 1
            db.commit()
        assert other_device.get(f"{AUTH}/me").status_code == 401


def test_trip_reads_follow_account_even_after_new_login(database, tokyo_examples):
    first = {"username": "A_traveller", "password": secrets.token_urlsafe(20)}
    second = {"username": "B_traveller", "password": secrets.token_urlsafe(20)}
    with TestClient(main.app) as client:
        assert client.get("/api/v1/trips").status_code == 401
        owner = client.post(f"{AUTH}/register", json=first).json()
        created = client.post("/api/v1/trips", json=tokyo_examples["create_request"])
        assert created.status_code == 201
        path = f"/api/v1/trips/{created.json()['trip_id']}"
        inputs = client.post(f"{path}/inputs/confirm", json=tokyo_examples["confirm_request"])
        assert inputs.status_code == 200
        assert client.get(path).json()["title"] == "Tokyo"
        client.post(f"{AUTH}/logout")
        assert client.get(f"{path}/inputs/current").status_code == 401
        client.post(f"{AUTH}/register", json=second).raise_for_status()
        assert client.get("/api/v1/trips").json() == []
        assert client.get(path).status_code == 404
        assert client.get(f"{path}/inputs/current").status_code == 404
        assert client.post(f"{path}/inputs/confirm", json=tokyo_examples["confirm_request"]).status_code == 404
        client.post(f"{AUTH}/logout")

    with TestClient(main.app) as other_device:
        assert other_device.post(f"{AUTH}/login", json={
            **first, "username": first["username"].lower(),
        }).json() == owner
        assert other_device.get("/api/v1/trips").json() == [other_device.get(path).json()]
        assert other_device.get(f"{path}/inputs/current").json()["input_version_id"] == inputs.json()["input_version_id"]


def test_duplicate_validation_and_cookie_boundaries(database):
    credentials = {"username": "Demo_123", "password": secrets.token_urlsafe(20)}
    with TestClient(main.app, base_url="https://testserver") as client:
        created = client.post(f"{AUTH}/register", json=credentials)
        assert "Secure" in created.headers["set-cookie"]
        assert client.post(f"{AUTH}/register", json={**credentials, "username": "demo_123"}).status_code == 409
        invalid = client.post(f"{AUTH}/register", json={**credentials, "password": credentials["password"] * 15})
        assert invalid.status_code == 400 and credentials["password"] not in invalid.text
        assert client.post(f"{AUTH}/logout", headers={"Origin": "https://other.example"}).status_code == 403
        assert client.get(f"{AUTH}/me").status_code == 200
        old = client.cookies[COOKIE_NAME]
        assert client.post(f"{AUTH}/login", json=credentials).status_code == 200
        with Session(database) as db:
            assert db.get(LoginSession, session_digest(old)) is None
            assert len(db.scalars(select(User)).all()) == 1
