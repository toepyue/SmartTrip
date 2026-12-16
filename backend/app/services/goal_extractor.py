"""Natural-language English travel goal extractor (AI-assisted + deterministic fallback).

Extracts structured draft fields (origin, destination, dates, timezone, budget, currency,
preferences, and fixed events) from an English travel goal.
- Redacts PII via services.privacy.redact_text before calling the LLM (NFR-A6).
- Validates and normalizes every LLM-extracted field deterministically (Decimal, ZoneInfo).
- Falls back to rule-based English extraction when DeepSeek is unconfigured or unavailable.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.adapters.base import llm_ready
from app.adapters.live.cities import CITIES, infer_timezone, lookup_city
from app.api.trip_inputs import REQUIRED_FIELDS, SUPPORTED_CURRENCIES, FixedEvent, TripDraft
from app.services.deepseek_client import DeepSeekClient, LlmClientError
from app.services.privacy import redact_text

logger = logging.getLogger(__name__)

_CURRENCY_ALIASES: dict[str, str] = {
    "cny": "CNY", "rmb": "CNY", "yuan": "CNY",
    "usd": "USD", "us$": "USD", "$": "USD", "dollar": "USD", "dollars": "USD",
    "eur": "EUR", "€": "EUR", "euro": "EUR", "euros": "EUR",
    "gbp": "GBP", "£": "GBP", "pound": "GBP", "pounds": "GBP",
    "jpy": "JPY", "yen": "JPY",
    "hkd": "HKD", "hk$": "HKD",
    "sgd": "SGD", "s$": "SGD",
}

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_SYSTEM_PROMPT = """You extract structured travel planning inputs from an English travel request.
Return ONLY a JSON object with these exact keys (use null when not mentioned, [] for empty arrays):
{
  "origin": string | null,
  "destination": string | null,
  "start_date": "YYYY-MM-DD" | null,
  "end_date": "YYYY-MM-DD" | null,
  "timezone": string | null,
  "budget_amount": string | null,
  "currency": "CNY" | "USD" | "EUR" | "GBP" | "JPY" | "HKD" | "SGD" | null,
  "preferences": [string],
  "fixed_events": [
    {
      "title": string,
      "date": "YYYY-MM-DD",
      "start_time": "HH:MM",
      "end_time": "HH:MM",
      "location": string | null
    }
  ]
}

Rules:
- Single destination only: if the user mentions multiple alternative destinations (e.g. "Tokyo or Osaka"), set destination to null.
- Dates: resolve relative/partial dates (like "Dec 20 for 3 days") using the provided reference date; "3 days" inclusive means end_date = start_date + 2 days. Keep trip length 1 to 7 days inclusive.
- Timezone: infer the destination's IANA timezone (e.g. "Europe/London", "Asia/Tokyo").
- Budget: numeric string without commas or symbols (e.g. "20000.00"). Map RMB/yuan->CNY, $/dollars->USD, £/pounds->GBP, €/euros->EUR, yen->JPY.
- Fixed events: extract any locked meetings, flights, conferences, or appointments with local 24h HH:MM times. If only a start time is stated (e.g. "meeting at 10am"), assume a 1-hour duration.
- Preferences: short English phrases like "direct flight", "near city center", "shorter commute", "morning flight".
- Never invent values that are not implied by the text."""


@dataclass
class ExtractionResult:
    draft: TripDraft
    missing_fields: list[str]
    extractor: str  # "llm" | "rule_fallback"
    warnings: list[str] = field(default_factory=list)


def _normalize_currency(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    key = raw.strip().lower()
    mapped = _CURRENCY_ALIASES.get(key, raw.strip().upper())
    return mapped if mapped in SUPPORTED_CURRENCIES else None


def _normalize_amount(raw: Any) -> str | None:
    if raw is None:
        return None
    cleaned = re.sub(r"[,\s]", "", str(raw).strip())
    if not cleaned:
        return None
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not dec.is_finite() or dec <= 0:
        return None
    return str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _normalize_date(raw: Any) -> date | None:
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _normalize_timezone(raw_tz: Any, destination: str | None) -> str | None:
    if isinstance(raw_tz, str) and raw_tz.strip():
        candidate = raw_tz.strip()
        try:
            ZoneInfo(candidate)
            return candidate
        except (ZoneInfoNotFoundError, ValueError):
            pass
    if destination:
        return infer_timezone(destination)
    return None


def _local_to_utc_iso(day: date, hhmm: str, tz_name: str) -> str | None:
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", hhmm.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    dt0 = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone, fold=0)
    dt1 = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone, fold=1)
    # Reject nonexistent or ambiguous local times around DST transitions.
    if dt0.astimezone(dt_timezone.utc).astimezone(zone).replace(tzinfo=None) != dt0.replace(tzinfo=None):
        return None
    if dt0.utcoffset() != dt1.utcoffset():
        return None
    return dt0.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_fixed_events(
    raw_events: Any,
    tz_name: str | None,
    start_date: date | None,
    end_date: date | None,
    warnings: list[str],
) -> list[FixedEvent]:
    if not isinstance(raw_events, list) or not tz_name:
        return []
    result: list[FixedEvent] = []
    for idx, item in enumerate(raw_events[:10], start=1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        ev_date = _normalize_date(item.get("date"))
        start_time = str(item.get("start_time") or "").strip()
        end_time = str(item.get("end_time") or "").strip()
        if not title or ev_date is None or not start_time:
            continue
        if not end_time:
            m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", start_time)
            if m:
                end_h = min(23, int(m.group(1)) + 1)
                end_time = f"{end_h:02d}:{m.group(2)}"
        start_utc = _local_to_utc_iso(ev_date, start_time, tz_name)
        end_utc = _local_to_utc_iso(ev_date, end_time, tz_name)
        if not start_utc or not end_utc or end_utc <= start_utc:
            warnings.append(f"Skipped fixed event '{title}' due to invalid local time.")
            continue
        if start_date and end_date and not (start_date <= ev_date <= end_date):
            warnings.append(f"Skipped fixed event '{title}' outside the trip dates.")
            continue
        loc = str(item.get("location") or "").strip() or None
        try:
            result.append(
                FixedEvent(
                    id=f"E-{idx:02d}",
                    title=title,
                    start_utc=start_utc,
                    end_utc=end_utc,
                    tz=tz_name,
                    location=loc,
                    locked=True,
                )
            )
        except ValueError:
            warnings.append(f"Skipped fixed event '{title}' due to validation error.")
    return result


def _validate_extracted_payload(data: dict[str, Any], warnings: list[str]) -> TripDraft:
    origin = str(data.get("origin") or "").strip() or None
    destination = str(data.get("destination") or "").strip() or None
    if destination and re.search(r"[/;、]|\s+(?:or|and)\s+", destination, re.IGNORECASE):
        warnings.append("Multiple destinations were mentioned; please select one destination.")
        destination = None

    start = _normalize_date(data.get("start_date"))
    end = _normalize_date(data.get("end_date"))
    if start and end and not (0 <= (end - start).days <= 6):
        warnings.append("Extracted dates span outside 1–7 days; please adjust start and end dates.")
        start = None
        end = None

    tz_name = _normalize_timezone(data.get("timezone"), destination)
    amount = _normalize_amount(data.get("budget_amount"))
    currency = _normalize_currency(data.get("currency"))

    raw_prefs = data.get("preferences")
    preferences: list[str] = []
    if isinstance(raw_prefs, list):
        for p in raw_prefs:
            text = str(p or "").strip()
            if text and text not in preferences:
                preferences.append(text)

    fixed_events = _normalize_fixed_events(
        data.get("fixed_events"), tz_name, start, end, warnings
    )

    return TripDraft(
        origin=origin,
        destination=destination,
        start_date=start.isoformat() if start else None,
        end_date=end.isoformat() if end else None,
        timezone=tz_name,
        budget_amount=amount,
        currency=currency,
        preferences=preferences,
        fixed_events=fixed_events,
    )


def _resolve_month_day(month: int, day: int, today: date) -> date | None:
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate >= today:
            return candidate
    return None


def _rule_extract_english(goal: str, today: date) -> dict[str, Any]:
    """Enhanced deterministic English fallback extractor when DeepSeek is unavailable."""
    fields: dict[str, Any] = {"preferences": [], "fixed_events": []}

    # 1) Cities: match known English city names / codes in "from X" and "to/in/visit Y"
    city_names = sorted(
        {c.canonical for c in CITIES} | {c.iata for c in CITIES},
        key=len,
        reverse=True,
    )
    city_pattern = "|".join(re.escape(name) for name in city_names)

    m_origin = re.search(rf"\bfrom\s+({city_pattern})\b", goal, re.IGNORECASE)
    if m_origin:
        info = lookup_city(m_origin.group(1))
        fields["origin"] = info.canonical if info else m_origin.group(1)

    m_dest = re.search(rf"\b(?:to|in|visit)\s+({city_pattern})\b", goal, re.IGNORECASE)
    if m_dest:
        dest_raw = m_dest.group(1)
        # Reject ambiguous "Tokyo or Osaka"
        after = goal[m_dest.end(): m_dest.end() + 25]
        if not re.match(r"\s*(?:or|and|/)\s+\w+", after, re.IGNORECASE):
            info = lookup_city(dest_raw)
            fields["destination"] = info.canonical if info else dest_raw
            if info:
                fields["timezone"] = info.timezone

    # 2) Budget & currency (e.g. "CNY 20000", "20000 CNY", "$3000", "£2,500")
    m_cur_first = re.search(
        r"(?:\b(CNY|RMB|USD|EUR|GBP|JPY|HKD|SGD)\b|([£€$]))\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?",
        goal,
        re.IGNORECASE,
    )
    m_num_first = re.search(
        r"\b([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?\s*(CNY|RMB|USD|EUR|GBP|JPY|HKD|SGD|dollars|pounds|euros|yen)\b",
        goal,
        re.IGNORECASE,
    )
    if m_cur_first:
        fields["currency"] = _normalize_currency(m_cur_first.group(1) or m_cur_first.group(2))
        whole = m_cur_first.group(3).replace(",", "")
        frac = m_cur_first.group(4) or "00"
        fields["budget_amount"] = f"{whole}.{frac}"
    elif m_num_first:
        whole = m_num_first.group(1).replace(",", "")
        frac = m_num_first.group(2) or "00"
        fields["budget_amount"] = f"{whole}.{frac}"
        fields["currency"] = _normalize_currency(m_num_first.group(3))

    # 3) Dates: ISO pair, or "Dec 20 to Dec 22", or "Dec 20 for 3 days"
    iso_dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", goal)
    if len(iso_dates) >= 2:
        fields["start_date"], fields["end_date"] = iso_dates[0], iso_dates[1]
    else:
        md_matches = re.findall(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
            r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?\b",
            goal,
            re.IGNORECASE,
        )
        resolved = [
            d for m_str, d_str in md_matches
            if (d := _resolve_month_day(_MONTHS[m_str.lower()], int(d_str), today)) is not None
        ]
        if len(resolved) >= 2:
            fields["start_date"] = resolved[0].isoformat()
            fields["end_date"] = resolved[1].isoformat()
        elif len(resolved) == 1:
            fields["start_date"] = resolved[0].isoformat()
            m_days = re.search(r"\b(?:for\s+)?([1-7])\s+days?\b", goal, re.IGNORECASE)
            m_nights = re.search(r"\b(?:for\s+)?([1-6])\s+nights?\b", goal, re.IGNORECASE)
            if m_days:
                fields["end_date"] = (resolved[0] + timedelta(days=int(m_days.group(1)) - 1)).isoformat()
            elif m_nights:
                fields["end_date"] = (resolved[0] + timedelta(days=int(m_nights.group(1)))).isoformat()

    # 4) Common English preferences
    for phrase in ("direct flight", "nonstop", "shorter commute", "near city center", "morning flight", "business"):
        if phrase in goal.lower():
            fields["preferences"].append(phrase)

    return fields


def extract_goal(
    raw_goal: str,
    *,
    use_llm: bool = True,
    today: date | None = None,
    llm_client: DeepSeekClient | None = None,
) -> ExtractionResult:
    """Extract structured TripDraft from an English travel goal."""
    cleaned_goal = raw_goal.strip()
    ref_today = today or date.today()
    warnings: list[str] = []

    if use_llm and (llm_client is not None or llm_ready()):
        redacted = redact_text(cleaned_goal)
        client = llm_client or DeepSeekClient()
        try:
            user_prompt = f"Reference date (today): {ref_today.isoformat()}\nTravel request: {redacted}"
            raw_json, _ = client.chat_json(_SYSTEM_PROMPT, user_prompt)
            draft = _validate_extracted_payload(raw_json, warnings)
            missing = [f for f in REQUIRED_FIELDS if getattr(draft, f) is None]
            return ExtractionResult(
                draft=draft,
                missing_fields=missing,
                extractor="llm",
                warnings=warnings,
            )
        except LlmClientError as exc:
            logger.warning("LLM goal extraction failed, falling back to rules: %s", exc)
            warnings.append("AI extraction was unavailable; used local rule extraction instead.")
        finally:
            if llm_client is None:
                client.close()

    fallback_data = _rule_extract_english(cleaned_goal, ref_today)
    draft = _validate_extracted_payload(fallback_data, warnings)
    missing = [f for f in REQUIRED_FIELDS if getattr(draft, f) is None]
    return ExtractionResult(
        draft=draft,
        missing_fields=missing,
        extractor="rule_fallback",
        warnings=warnings,
    )


__all__ = ["ExtractionResult", "extract_goal"]
