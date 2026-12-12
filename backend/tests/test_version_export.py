"""行程导出测试（P4，M3，UC-09）。

覆盖：HTML 独立可读且转义用户文本、ICS 符合 RFC 5545 并带时区、格式校验、登录与归属。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import main
from app.services.export_service import render_ics


@pytest.fixture
def planned(database, tokyo_examples, monkeypatch):
    monkeypatch.setenv("SMARTTRIP_DEMO_CASE", "baseline")
    with TestClient(main.app) as client:
        client.post("/api/v1/auth/register", json={
            "username": "ExportOwner", "password": "travel-test-only",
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
        yield client, f"{root}/versions/{version_id}/export"


def test_html_export_is_standalone_and_readable(planned):
    client, path = planned
    response = client.get(path, params={"format": "html"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert 'attachment; filename="smarttrip-trip-v1.html"' == response.headers["content-disposition"]
    html = response.text
    assert html.startswith("<!DOCTYPE html>")
    for expected in ["MOCK", "Valid against evidence", "16:30", "10:00–11:00", "LOCKED",
                     "CNY 4,800.00", "CNY 200.00", "Asia/Tokyo", "T-12"]:
        assert expected in html
    assert "<script" not in html and "http" not in html


def test_ics_export_has_timezone_and_events(planned):
    client, path = planned
    response = client.get(path, params={"format": "ics"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    ics = response.text
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert "TZID:Asia/Tokyo" in ics and "TZOFFSETTO:+0900" in ics
    assert "DTSTART;TZID=Asia/Tokyo:20261116T163000" in ics
    assert "DTSTART;TZID=Asia/Tokyo:20261117T100000" in ics
    assert "DTEND;TZID=Asia/Tokyo:20261117T110000" in ics
    assert ics.count("BEGIN:VEVENT") == 2
    assert "STATUS:TENTATIVE" in ics


def test_ics_escapes_text_and_folds_long_lines():
    version = {
        "version_id": "v", "version_num": 1, "state": "Accepted",
        "validation": {"status": "Valid against evidence"}, "evidence": [],
        "items": [{"item_id": "a", "title": "Meeting; budget, review " + "x" * 120,
                   "start_utc": "2026-11-17T01:00:00Z", "end_utc": "2026-11-17T02:00:00Z",
                   "tz": "Asia/Tokyo", "locked": True, "evidence_ids": []}],
    }
    ics = render_ics(version, "Tokyo, Japan", datetime(2026, 11, 16, tzinfo=timezone.utc))
    assert "SUMMARY:Meeting\\; budget\\, review" in ics
    assert "STATUS:CONFIRMED" in ics
    assert "\r\n " in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


def test_export_rejects_unknown_format_and_checks_access(planned):
    client, path = planned
    assert client.get(path, params={"format": "pdf"}).status_code == 400
    with TestClient(main.app) as anonymous:
        assert anonymous.get(path).status_code == 401
    with TestClient(main.app) as other:
        other.post("/api/v1/auth/register", json={
            "username": "ExportStranger", "password": "travel-test-only",
        }).raise_for_status()
        assert other.get(path).status_code == 404
