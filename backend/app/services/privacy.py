"""隐私脱敏器（P1 负责，NFR-A6）。

调用 LLM 前剥离 PII（姓名、会议标题、参会人、邮箱、证件、支付信息、精确住址），
并校验 ``trip.model_consent == True``。所有函数都是纯函数，便于契约测试。

脱敏策略：
  - 结构化字段中，会议 ``title`` 与 ``location`` 属于“会议标题/精确住址”，整体替换为
    ``<redacted>``；时间、时区、预算等非 PII 字段原样保留。
  - 自由文本（origin/destination/preferences 等）用 ``redact_text`` 就地替换
    邮箱、13–19 位证件/卡号，以及“门牌号 + 街道 + 街道类型”的精确住址。
"""
from __future__ import annotations

import re
from typing import Any

REDACTED = "<redacted>"

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# 13–19 位连续数字（信用卡/身份证/证件号），允许空格或连字符分隔。
_CARD_RE = re.compile(r"\b(?:\d[ \-]?){13,19}\b")
# 精确住址启发式：门牌号 + 街道名 + 常见街道类型（英文）。
_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z][A-Za-z0-9.,'\-]*(?:\s+[A-Za-z][A-Za-z0-9.,'\-]*){0,3}"
    r"\s+(?:street|st|avenue|ave|road|rd|boulevard|blvd|lane|ln|drive|dr|place|pl|court|ct)\b",
    re.IGNORECASE,
)


def redact_text(text: str | None) -> str:
    """对一段自由文本做 PII 脱敏（邮箱、证件/卡号、精确住址）。"""
    if not text:
        return text or ""
    out = _EMAIL_RE.sub(REDACTED, text)
    out = _CARD_RE.sub(REDACTED, out)
    out = _ADDRESS_RE.sub(REDACTED, out)
    return out


def redact_for_model(confirmed: Any) -> dict:
    """返回可安全发送给 LLM 的结构化输入。

    剔除会议标题与精确地点（NFR-A6 的“会议标题 / 精确家庭住址”），
    保留 LLM 做候选建议所需的时间、时区、预算与偏好。
    """
    return {
        "origin": redact_text(confirmed.origin),
        "destination": redact_text(confirmed.destination),
        "start_date": confirmed.start_date,
        "end_date": confirmed.end_date,
        "timezone": confirmed.timezone,
        "budget_amount": confirmed.budget_amount,
        "currency": confirmed.currency,
        "fixed_events": [
            {
                "id": event.id,
                "start_utc": event.start_utc,
                "end_utc": event.end_utc,
                "tz": event.tz,
                "locked": event.locked,
                "title": REDACTED,
                "location": REDACTED,
            }
            for event in confirmed.fixed_events
        ],
        "preferences": [redact_text(p) for p in confirmed.preferences],
    }


def may_send_to_model(consent: bool, confirmed: Any) -> tuple[bool, dict]:
    """NFR-A6 门禁：未授权返回 ``(False, {})``，授权则返回 ``(True, 脱敏 payload)``。"""
    if not consent:
        return False, {}
    return True, redact_for_model(confirmed)


__all__ = ["REDACTED", "redact_text", "redact_for_model", "may_send_to_model"]
