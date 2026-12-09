"""计算 API 端点冒烟测试（P1，UC-05）。

覆盖三个端点的正常路径，以及 INVALID_INPUT / INVALID_TIME 到 HTTP 400 的映射。
断言数值来自 SRS AT-04/AT-05 与 docs/03-data-and-api-contracts.md 第 3 节。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

BUDGET = {
    "base_currency": "CNY",
    "confirmed_budget": "5000.00",
    "lines": [
        {"item_id": "t", "category": "transport", "quantity": 1, "unit_price": "1800.00", "currency": "CNY", "evidence_id": "T-12"},
        {"item_id": "h", "category": "lodging", "quantity": 1, "unit_price": "1800.00", "currency": "CNY", "evidence_id": "H-07"},
        {"item_id": "l", "category": "local", "quantity": 1, "unit_price": "300.00", "currency": "CNY", "evidence_id": "R-09"},
        {"item_id": "m", "category": "meals", "quantity": 1, "unit_price": "600.00", "currency": "CNY", "evidence_id": "MEALS"},
        {"item_id": "c", "category": "contingency", "quantity": 1, "unit_price": "300.00", "currency": "CNY", "evidence_id": "CONT"},
    ],
    "fx_rates": {
        "CNY": {"rate": "1.0", "evidence_id": "FX-BASE", "observed_at": "2026-11-16T00:00:00Z"},
        "JPY": {"rate": "0.048", "evidence_id": "FX-01", "observed_at": "2026-11-16T00:00:00Z"},
    },
}

SCHEDULE = {
    "start_date": "2026-11-17",
    "end_date": "2026-11-17",
    "timezone": "Asia/Tokyo",
    "items": [
        {"item_id": "arrival", "start_utc": "2026-11-17T00:40:00Z", "end_utc": "2026-11-17T00:40:00Z", "tz": "Asia/Tokyo"},
        {"item_id": "meeting", "start_utc": "2026-11-17T01:00:00Z", "end_utc": "2026-11-17T02:00:00Z", "tz": "Asia/Tokyo", "locked": True},
    ],
    "routes": [{"from_item_id": "arrival", "to_item_id": "meeting", "duration_min": 45, "evidence_id": "R-T99"}],
    "buffer_min": 15,
}


def test_budget_endpoint_returns_4800_headroom_200() -> None:
    resp = client.post("/api/v1/calculation/budget", json=BUDGET)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "pass"
    assert body["grand_total"] == "4800.00"
    assert body["headroom"] == "200.00"
    assert body["category_totals"]["transport"] == "1800.00"


def test_schedule_endpoint_transfer_buffer_fails() -> None:
    resp = client.post("/api/v1/calculation/schedule", json=SCHEDULE)
    assert resp.status_code == 200
    assert resp.json()["status"] == "fail"


def test_validate_endpoint_returns_input_hash() -> None:
    resp = client.post(
        "/api/v1/calculation/validate",
        json={"budget": BUDGET, "schedule": SCHEDULE, "evidence": []},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "Invalid"  # 换乘缓冲 fail -> Invalid
    assert len(body["input_hash"]) == 64  # SHA-256 十六进制


def test_budget_invalid_input_returns_400() -> None:
    bad = {**BUDGET, "lines": [{**BUDGET["lines"][0], "unit_price": "not-a-number"}]}
    resp = client.post("/api/v1/calculation/budget", json=bad)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_INPUT"


def test_schedule_invalid_time_returns_400() -> None:
    bad = {
        **SCHEDULE,
        "items": [{**SCHEDULE["items"][0], "start_utc": "2026-11-17T00:40:00", "end_utc": "not-a-time"}],
    }
    resp = client.post("/api/v1/calculation/schedule", json=bad)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_TIME"
