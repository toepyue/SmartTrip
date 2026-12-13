"""隐私脱敏器测试（P1，M4 / NFR-A6）。"""
from __future__ import annotations

from app.agent.state import ConfirmedInput, FixedEvent
from app.services.privacy import REDACTED, may_send_to_model, redact_for_model, redact_text


def _confirmed() -> ConfirmedInput:
    return ConfirmedInput(
        trip_id="t", input_version_id="i", version_num=1, status="confirmed",
        origin="Shanghai", destination="Tokyo",
        start_date="2026-11-16", end_date="2026-11-18", timezone="Asia/Tokyo",
        budget_amount="5000.00", currency="CNY",
        fixed_events=[
            FixedEvent(id="E-01", title="Q3 review with Alice", start_utc="2026-11-17T01:00:00Z",
                       end_utc="2026-11-17T02:00:00Z", tz="Asia/Tokyo",
                       location="123 Main Street", locked=True),
        ],
        preferences=["public transit", "contact bob@example.com"],
    )


def test_redact_text_strips_email_card_and_address():
    text = "Reach alice@example.com or 4111 1111 1111 1111 at 123 Main Street."
    out = redact_text(text)
    assert "alice@example.com" not in out
    assert "4111" not in out
    assert "Main Street" not in out
    assert out.count(REDACTED) == 3


def test_redact_text_preserves_plain_city_names():
    assert redact_text("Shanghai") == "Shanghai"
    assert redact_text("Tokyo") == "Tokyo"
    assert redact_text("") == ""


def test_redact_for_model_strips_meeting_title_and_location():
    payload = redact_for_model(_confirmed())
    event = payload["fixed_events"][0]
    assert event["title"] == REDACTED
    assert event["location"] == REDACTED
    # 时间/时区保留，供 LLM 做与可行性无关的建议
    assert event["start_utc"] == "2026-11-17T01:00:00Z"
    assert event["tz"] == "Asia/Tokyo"
    # 自由文本偏好里的邮箱被替换
    assert "bob@example.com" not in " ".join(payload["preferences"])
    assert payload["destination"] == "Tokyo"


def test_may_send_to_model_requires_consent():
    ok, payload = may_send_to_model(False, _confirmed())
    assert ok is False and payload == {}
    ok, payload = may_send_to_model(True, _confirmed())
    assert ok is True and bool(payload)
