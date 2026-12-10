"""打地基冒烟测试：验证应用可启动、契约可导入。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_health() -> None:
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "smarttrip"


def test_calculation_schemas_importable() -> None:
    from app.calculation.schemas import (  # noqa: F401
        CalculateBudgetRequest,
        CheckScheduleRequest,
        ValidateItineraryRequest,
    )


def test_fixture_loads() -> None:
    import json
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[1] / "app" / "adapters" / "fixtures" / "tokyo.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    assert data["meta"]["mode"] == "MOCK"
    ids = [t["source_id"] for t in data["transport"]]
    assert "T-12" in ids and "T-15" in ids and "T-99" in ids
