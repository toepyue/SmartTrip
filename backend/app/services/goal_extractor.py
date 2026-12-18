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
    "cny": "CNY", "rmb": "CNY", "yuan": "CNY", "元": "CNY", "人民币": "CNY", "块": "CNY",
    "usd": "USD", "us$": "USD", "$": "USD", "dollar": "USD", "dollars": "USD", "美元": "USD",
    "eur": "EUR", "€": "EUR", "euro": "EUR", "euros": "EUR", "欧元": "EUR",
    "gbp": "GBP", "£": "GBP", "pound": "GBP", "pounds": "GBP", "英镑": "GBP",
    "jpy": "JPY", "yen": "JPY", "日元": "JPY",
    "hkd": "HKD", "hk$": "HKD", "港币": "HKD",
    "sgd": "SGD", "s$": "SGD", "新币": "SGD",
}

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_SYSTEM_PROMPT = """You extract structured travel planning inputs from an English or Chinese travel request.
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
- Tolerate user typos, informal shorthand, and missing spaces around punctuation/dates (e.g. "from2027-01-18" -> start_date "2027-01-18", "busget"/"buget" -> budget, "40000.Show" -> budget 40000 + next sentence, "have a meet at 01-20 11:00-14:00" -> fixed event "Meeting" on 2027-01-20 11:00-14:00).
- Normalize origin and destination city names to canonical English city names when obvious (e.g. 上海->Shanghai, 纽约->New York, 伦敦->London, 东京->Tokyo).
- Single destination only: if the user mentions multiple alternative destinations (e.g. "Tokyo or Osaka" / "东京或大阪"), set destination to null.
- Dates: resolve relative/partial/short numeric dates (like "Dec 20 for 3 days", "01-20", "1/20", or "12月20日玩3天") using the trip's year when known, otherwise the provided reference date. Preserve the full requested duration, including across months and years. Count both dates for days (N days ends N-1 days after departure, N nights ends N days after departure). Never shorten a trip.
- Timezone: infer the destination's IANA timezone (e.g. "Europe/London", "America/New_York", "Asia/Tokyo").
- Budget: numeric string without commas or symbols (e.g. "20000.00"). Map RMB/yuan/元/人民币->CNY, $/dollars->USD, £/pounds->GBP, €/euros->EUR, yen/日元->JPY.
- Fixed events: extract ANY dated and timed meetings ("meet"/"meeting"), museum/attraction visits, conferences, or appointments with local 24h HH:MM times (e.g. "Visit The Met Fifth Avenue on Jan 20 11:00-13:00", "have a meet at 01-20 11:00-14:00", "client meeting on Dec 21 10:00-11:30 at Canary Wharf"). If only a start time is stated (e.g. "meeting at 10am"), assume a 1-hour duration. Set location to null if no venue was mentioned.
- Preferences: preserve ONLY the preferences the user explicitly asked for as concise phrases — e.g. "direct flight", "morning flight", "near city center", "shorter commute", "lower hotel tier", "daily visits", "2 photo spots", "photo stop each day", "subway from hotel", "check opening hours". Map an explicit request for activities (活动) to "daily visits" and an explicit refusal to "no activities". Do NOT add "daily visits", "sightseeing", or dining preferences unless the user explicitly asked for them.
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
    try:
        utc = dt0.astimezone(dt_timezone.utc)
    except OverflowError:
        return None
    if utc.astimezone(zone).replace(tzinfo=None) != dt0.replace(tzinfo=None):
        return None
    if dt0.utcoffset() != dt1.utcoffset():
        return None
    return utc.isoformat().replace("+00:00", "Z")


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
    if start and end and end < start:
        warnings.append("End date must be on or after the start date.")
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


_MONTH_TOKEN_RE = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_WEEKDAY_RE = r"(?:(?:Mon|Tue(?:s)?|Wed(?:nes)?|Thu(?:rs)?|Fri|Sat(?:ur)?|Sun)(?:day)?\.?,?\s+)?"
_DURATION = r"(?<![\d.+-])([1-9][0-9]*)\s*(days?\b|nights?\b|天|晚)"
_ISO_DURATION_RE = re.compile(
    rf"(?<!\d)(\d{{4}}-\d{{2}}-\d{{2}})\s*(?:for|玩|住|共)?\s*{_DURATION}", re.I,
)
_MONTH_DAY_DURATION_RE = re.compile(
    rf"\b({_MONTH_TOKEN_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s+for\s+{_DURATION}",
    re.IGNORECASE,
)
_ZH_DURATION_RE = re.compile(
    rf"(?:(\d{{4}})年)?(\d{{1,2}})月(\d{{1,2}})[日号]?.*?{_DURATION}"
)
_TIME_RANGE_RE = re.compile(
    r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)\s*(?:-|–|—|to)\s*([01]?\d|2[0-3]):([0-5]\d)(?!\d)",
    re.IGNORECASE,
)


def _set_duration_dates(fields: dict[str, Any], start: date, count: str, unit: str) -> None:
    """Retain the start and ask for an end date if the result is outside the calendar."""
    fields["start_date"] = start.isoformat()
    if len(count) > len(str(date.max.toordinal())):
        return
    nights = int(count) - int(unit.casefold() in {"day", "days", "天"})
    if 0 <= nights <= (date.max - start).days:
        fields["end_date"] = (start + timedelta(days=nights)).isoformat()


def _resolve_month_day(month: int, day: int, today: date) -> date | None:
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate >= today:
            return candidate
    return None


def _resolve_event_date(
    raw_iso: str | None,
    month_str: str | None,
    day_str: str | None,
    trip_start: date | None,
    trip_end: date | None,
    today: date,
) -> date | None:
    if raw_iso:
        return _normalize_date(raw_iso)
    if not month_str or not day_str:
        return None
    month = _MONTHS.get(month_str.lower())
    if month is None:
        return None
    day_num = int(day_str)
    if trip_start is not None:
        years = {trip_start.year}
        if trip_end is not None:
            years.add(trip_end.year)
        for yr in sorted(years):
            try:
                cand = date(yr, month, day_num)
            except ValueError:
                continue
            if trip_end is None or (trip_start <= cand <= trip_end):
                return cand
    return _resolve_month_day(month, day_num, today)


_COMMON_TLDS = {"com", "org", "net", "cn", "io", "edu", "gov", "uk", "co", "ai", "dev", "app"}


def _normalize_informal_goal(goal: str) -> str:
    """Normalize common typos and missing spaces without altering emails or decimal amounts."""
    # 1) Separate glued preposition + ISO date (e.g. "from2027-01-18" -> "from 2027-01-18")
    out = re.sub(r"\b(from|to|on|at|for)(\d{4}-\d{2}-\d{2})\b", r"\1 \2", goal, flags=re.IGNORECASE)
    # 2) Separate glued period + next sentence word (e.g. "40000.Show" / "day.have"), skipping emails/URLs/TLDs
    tokens = out.split(" ")
    fixed_tokens: list[str] = []
    for tok in tokens:
        if "@" in tok or "://" in tok:
            fixed_tokens.append(tok)
            continue
        def _split_dot(m: re.Match[str]) -> str:
            left, right = m.group(1), m.group(2)
            if right.lower() in _COMMON_TLDS:
                return m.group(0)
            return f"{left}. {right}"
        fixed_tokens.append(re.sub(r"([A-Za-z0-9]+)\.([A-Za-z]{2,})", _split_dot, tok))
    out = " ".join(fixed_tokens)
    # 3) Normalize common budget typos
    out = re.sub(r"\b(?:busget|buget|budegt|bugdet)\b", "budget", out, flags=re.IGNORECASE)
    return out


def _extract_rule_fixed_events(
    goal: str,
    trip_start: date | None,
    trip_end: date | None,
    today: date,
) -> list[dict[str, Any]]:
    """Extract explicit dated+timed visits/meetings in rule fallback mode."""
    events: list[dict[str, Any]] = []
    # Split into sentence-like segments while keeping commas inside a clause.
    segments = [seg.strip() for seg in re.split(r"[.!?;。！？；\n]+", goal) if seg.strip()]
    # Separate two timed clauses without splitting "Jan 20, 11:00–13:00".
    clauses = []
    for segment in segments:
        while (first := _TIME_RANGE_RE.search(segment)) and _TIME_RANGE_RE.search(segment, first.end()):
            separator = re.search(r"[,，]", segment[first.end():])
            if not separator:
                break
            cut = first.end() + separator.start()
            clauses.append(segment[:cut])
            segment = segment[cut + 1:].strip()
        clauses.append(segment)
    seen_slots: set[tuple[str, str, str]] = set()

    for seg in clauses:
        m_time = _TIME_RANGE_RE.search(seg)
        if not m_time:
            continue
        start_time = f"{int(m_time.group(1)):02d}:{m_time.group(2)}"
        end_time = f"{int(m_time.group(3)):02d}:{m_time.group(4)}"

        before_time = seg[: m_time.start()].strip()
        after_time = seg[m_time.end() :].strip()

        ev_date: date | None = None
        date_span_start: int | None = None

        # Match ISO date, English Month Day, numeric MM-DD / M/D, or Chinese M月D日 closest before the time range
        m_iso = None
        for m in re.finditer(r"\b(\d{4}-\d{2}-\d{2})\b", before_time):
            m_iso = m
        m_md = None
        for m in re.finditer(
            rf"(?:\b(?:on|for|at)\s+)?{_WEEKDAY_RE}\b({_MONTH_TOKEN_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
            before_time,
            re.IGNORECASE,
        ):
            m_md = m
        m_num_md = None
        for m in re.finditer(
            r"(?:\b(?:on|for|at)\s+)?(?<!\d-)(?<!\d/)\b(0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])\b",
            before_time,
            re.IGNORECASE,
        ):
            m_num_md = m
        m_zh = None
        for m in re.finditer(r"(\d{1,2})月(\d{1,2})[日号]?", before_time):
            m_zh = m

        # Pick whichever date match occurs latest (closest to the time range)
        candidates: list[tuple[int, str, re.Match[str]]] = []
        if m_iso:
            candidates.append((m_iso.start(), "iso", m_iso))
        if m_md:
            candidates.append((m_md.start(), "md", m_md))
        if m_num_md:
            # Ignore numeric MM-DD that is actually the tail of an ISO YYYY-MM-DD match
            if not (m_iso and m_iso.start() <= m_num_md.start() <= m_iso.end()):
                candidates.append((m_num_md.start(), "num_md", m_num_md))
        if m_zh:
            candidates.append((m_zh.start(), "zh", m_zh))

        if candidates:
            _, kind, best = max(candidates, key=lambda x: x[0])
            if kind == "iso":
                ev_date = _resolve_event_date(best.group(1), None, None, trip_start, trip_end, today)
                date_span_start = best.start()
                m_prep = re.search(r"\b(?:on|for|at)\s+$", before_time[:date_span_start], re.IGNORECASE)
                if m_prep:
                    date_span_start = m_prep.start()
            elif kind == "md":
                ev_date = _resolve_event_date(None, best.group(1), best.group(2), trip_start, trip_end, today)
                date_span_start = best.start()
            elif kind in {"num_md", "zh"}:
                month_num, day_num = int(best.group(1)), int(best.group(2))
                if 1 <= month_num <= 12 and 1 <= day_num <= 31:
                    if trip_start is not None:
                        for yr in sorted({trip_start.year, (trip_end or trip_start).year}):
                            try:
                                cand = date(yr, month_num, day_num)
                                if trip_end is None or trip_start <= cand <= trip_end:
                                    ev_date = cand
                                    break
                            except ValueError:
                                pass
                    if ev_date is None:
                        ev_date = _resolve_month_day(month_num, day_num, today)
                date_span_start = best.start()

        if ev_date is None:
            continue

        # Infer title & location from text around date/time.
        raw_prefix = before_time[:date_span_start].strip(" ,:-–—") if date_span_start is not None else ""
        # Take the last comma-separated clause if the prefix starts with trip metadata (e.g. "budget 20000 CNY, client meeting")
        if "," in raw_prefix:
            raw_prefix = raw_prefix.rsplit(",", 1)[-1].strip()
        if "，" in raw_prefix:
            raw_prefix = raw_prefix.rsplit("，", 1)[-1].strip()

        location: str | None = None
        m_after_loc = re.match(r"^(?:at|in|@)\s+(.+?)(?:,|$)", after_time, re.IGNORECASE)
        if m_after_loc:
            location = m_after_loc.group(1).strip(" .,")

        title = raw_prefix
        meeting_zh = re.match(r"在(.+?)(?:开会|参加会议|举行会议)", after_time)
        if meeting_zh:
            location = meeting_zh.group(1).strip()
            title = "Meeting"
        # Handle "Check hours at The Met Fifth Avenue" -> title "Visit The Met Fifth Avenue", location "The Met Fifth Avenue"
        m_hours_at = re.match(r"^check\s+(?:opening\s+)?hours\s+(?:at|for|of)\s+(.+)$", title, re.IGNORECASE)
        if m_hours_at:
            venue = m_hours_at.group(1).strip(" .,")
            location = location or venue
            title = f"Visit {venue}"
        elif re.fullmatch(r"(?:i\s+)?(?:have\s+)?(?:a\s+)?meet(?:ing)?", title, re.IGNORECASE):
            title = "Meeting"
        else:
            m_visit = re.match(r"^(?:visit|tour|see|go\s+to)\s+(.+)$", title, re.IGNORECASE)
            if m_visit and not location:
                location = m_visit.group(1).strip(" .,")
            else:
                m_at_in_title = re.search(r"\s+(?:at|in|@)\s+(.+)$", title, re.IGNORECASE)
                if m_at_in_title and not location:
                    location = m_at_in_title.group(1).strip(" .,")
                    title = title[: m_at_in_title.start()].strip()

        title = title.strip(" .,")
        if not title:
            title = f"Visit {location}" if location else "Scheduled event"

        slot_key = (ev_date.isoformat(), start_time, end_time)
        if slot_key in seen_slots:
            continue
        seen_slots.add(slot_key)
        events.append(
            {
                "title": title,
                "date": ev_date.isoformat(),
                "start_time": start_time,
                "end_time": end_time,
                "location": location,
            }
        )
    return events


def _extract_rule_preferences(goal: str) -> list[str]:
    """Extract rich travel preferences (flight, hotel, sightseeing, photo spots, transit)."""
    prefs: list[str] = []
    lower = goal.lower()

    def add(pref: str) -> None:
        cleaned = pref.strip()
        if cleaned and cleaned.lower() not in {p.lower() for p in prefs}:
            prefs.append(cleaned)

    # Flight & hotel preferences
    if "direct flight" in lower or "直飞" in goal:
        add("direct flight")
    elif "nonstop" in lower or "non-stop" in lower:
        add("nonstop")
    if "morning flight" in lower or "早班" in goal:
        add("morning flight")
    if "shorter commute" in lower or "通勤短" in goal:
        add("shorter commute")
    if "near city center" in lower or "市中心" in goal:
        add("near city center")
    if "business" in lower or "商务" in goal:
        add("business")
    if any(k in lower for k in ("budget hotel", "cheaper hotel", "lower hotel")) or "降低酒店" in goal:
        add("lower hotel tier")

    # Sightseeing & daily visits
    if any(k in lower for k in ("daily visits", "daily visit", "daily sightseeing", "plan daily")) or "每日景点" in goal:
        add("daily visits")
    elif any(k in lower for k in ("sightseeing", "attractions", "city tour")) or "景点" in goal:
        add("sightseeing")

    # Photo spots (preserve requested count / cadence!)
    m_photo_num = re.search(
        r"\b(\d+|one|two|three|four|five)\s+(?:great\s+|good\s+|best\s+)?photo\s*(?:spots?|stops?|locations?)\b",
        lower,
    )
    m_photo_zh = re.search(r"([1-5一二两三四五])\s*个?\s*(?:摄影点|拍照点|机位)", goal)
    if m_photo_num:
        word_map = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5"}
        cnt = word_map.get(m_photo_num.group(1), m_photo_num.group(1))
        add(f"{cnt} photo spots")
    elif m_photo_zh:
        zh_map = {"一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5"}
        cnt = zh_map.get(m_photo_zh.group(1), m_photo_zh.group(1))
        add(f"{cnt} photo spots")
    elif re.search(r"photo\s*(?:spot|stop)\s+(?:each|every)\s+day", lower) or "每天" in goal and ("摄影" in goal or "拍照" in goal):
        add("photo stop each day")
    elif any(k in lower for k in ("photo spot", "photo stop", "photography")) or any(k in goal for k in ("摄影", "拍照")):
        add("photo spots")

    # Transit mode (subway/metro from hotel)
    if (
        re.search(r"(?:subway|metro)(?:\s+\w+){0,2}\s+from\s+(?:my\s+|the\s+)?hotel|from\s+(?:my\s+|the\s+)?hotel.{0,25}(?:subway|metro)", lower)
        or ("酒店" in goal and "地铁" in goal)
    ):
        add("subway from hotel")
    elif any(k in lower for k in ("subway", "metro", "underground", "tube")) or "地铁" in goal:
        add("subway")
    elif "public transit" in lower or "公共交通" in goal:
        add("public transit")

    # Opening hours request (recorded transparently as preference so planner emits disclaimer)
    if re.search(r"check\s+(?:opening\s+)?hours|opening\s+hours", lower) or "营业时间" in goal or "开放时间" in goal:
        add("check opening hours")

    return prefs


def _rule_extract_english(goal: str, today: date) -> dict[str, Any]:
    """Enhanced deterministic English/Chinese fallback extractor when DeepSeek is unavailable."""
    fields: dict[str, Any] = {"preferences": [], "fixed_events": []}

    # 1) Cities: match English names, IATA codes, and Chinese city aliases
    en_city_names = sorted(
        {c.canonical for c in CITIES} | {c.iata for c in CITIES},
        key=len,
        reverse=True,
    )
    en_pattern = "|".join(re.escape(name) for name in en_city_names)

    zh_aliases = sorted(
        {a for c in CITIES for a in c.aliases if any("\u4e00" <= ch <= "\u9fff" for ch in a)},
        key=len,
        reverse=True,
    )
    zh_pattern = "|".join(re.escape(a) for a in zh_aliases)

    # English "from X to Y" or leading "X to Y"
    m_pair_en = re.search(
        rf"(?:\bfrom\s+)?\b({en_pattern})\s+(?:to|→|->)\s+({en_pattern})\b",
        goal,
        re.IGNORECASE,
    )
    if m_pair_en:
        o_info = lookup_city(m_pair_en.group(1))
        d_raw = m_pair_en.group(2)
        after = goal[m_pair_en.end() : m_pair_en.end() + 25]
        fields["origin"] = o_info.canonical if o_info else m_pair_en.group(1)
        if not re.match(r"\s*(?:or|and|/)\s+\w+", after, re.IGNORECASE):
            d_info = lookup_city(d_raw)
            fields["destination"] = d_info.canonical if d_info else d_raw
            if d_info:
                fields["timezone"] = d_info.timezone
    else:
        m_origin = re.search(rf"\bfrom\s+({en_pattern})\b", goal, re.IGNORECASE)
        if m_origin:
            info = lookup_city(m_origin.group(1))
            fields["origin"] = info.canonical if info else m_origin.group(1)

        m_dest = re.search(rf"\b(?:to|in|visit)\s+({en_pattern})\b", goal, re.IGNORECASE)
        if m_dest:
            dest_raw = m_dest.group(1)
            after = goal[m_dest.end() : m_dest.end() + 25]
            if not re.match(r"\s*(?:or|and|/)\s+\w+", after, re.IGNORECASE):
                info = lookup_city(dest_raw)
                fields["destination"] = info.canonical if info else dest_raw
                if info:
                    fields["timezone"] = info.timezone

    # Chinese city fallback ("从上海去/到/飞纽约" or "上海飞伦敦" or "去东京")
    if zh_pattern and ("origin" not in fields or "destination" not in fields):
        m_pair_zh = re.search(rf"(?:从)?({zh_pattern})\s*(?:到|去|飞往|飞|→|->)\s*({zh_pattern})", goal)
        if m_pair_zh:
            o_info = lookup_city(m_pair_zh.group(1))
            d_info = lookup_city(m_pair_zh.group(2))
            after = goal[m_pair_zh.end() : m_pair_zh.end() + 10]
            if "origin" not in fields and o_info:
                fields["origin"] = o_info.canonical
            if "destination" not in fields and d_info and not re.match(r"\s*(?:或者|或|和|/|、)", after):
                fields["destination"] = d_info.canonical
                fields["timezone"] = d_info.timezone
        elif "destination" not in fields:
            m_dest_zh = re.search(rf"(?:去|到|游览|玩)\s*({zh_pattern})", goal)
            if m_dest_zh:
                after = goal[m_dest_zh.end() : m_dest_zh.end() + 10]
                if not re.match(r"\s*(?:或者|或|和|/|、)", after):
                    d_info = lookup_city(m_dest_zh.group(1))
                    if d_info:
                        fields["destination"] = d_info.canonical
                        fields["timezone"] = d_info.timezone

    # 2) Budget & currency (English & Chinese)
    m_cur_first = re.search(
        r"(?:\b(CNY|RMB|USD|EUR|GBP|JPY|HKD|SGD)\b|([£€$])|(人民币))\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?",
        goal,
        re.IGNORECASE,
    )
    m_num_first = re.search(
        r"(?<![0-9.])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?\s*(CNY|RMB|USD|EUR|GBP|JPY|HKD|SGD|dollars|pounds|euros|yen|元|人民币|美元|欧元|英镑|日元|港币|新币)",
        goal,
        re.IGNORECASE,
    )
    if m_cur_first:
        fields["currency"] = _normalize_currency(m_cur_first.group(1) or m_cur_first.group(2) or m_cur_first.group(3))
        whole = m_cur_first.group(4).replace(",", "")
        frac = m_cur_first.group(5) or "00"
        fields["budget_amount"] = f"{whole}.{frac}"
    elif m_num_first:
        whole = m_num_first.group(1).replace(",", "")
        frac = m_num_first.group(2) or "00"
        fields["budget_amount"] = f"{whole}.{frac}"
        fields["currency"] = _normalize_currency(m_num_first.group(3))

    # 3) Dates: explicit range or start + duration BEFORE loose multi-date matching
    iso_pair = re.search(r"(?<!\d)(\d{4}-\d{2}-\d{2})\s*(?:to|until|-|–|—|~|至|到)\s*(\d{4}-\d{2}-\d{2})(?!\d)", goal, re.IGNORECASE)
    iso_dates = re.findall(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", goal)
    zh_full = re.search(
        r"(\d{4})年(\d{1,2})月(\d{1,2})[日号]?\s*(?:到|至|-|~|—)\s*"
        r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?", goal,
    )
    if zh_full:
        y, m, d, y2, m2, d2 = zh_full.groups()
        fields["start_date"] = f"{y}-{int(m):02d}-{int(d):02d}"
        end_year = int(y2) if y2 else int(y) + int(int(m2) < int(m))
        fields["end_date"] = f"{end_year}-{int(m2):02d}-{int(d2):02d}"
    elif iso_pair:
        fields["start_date"], fields["end_date"] = iso_pair.group(1), iso_pair.group(2)
    elif iso_duration := _ISO_DURATION_RE.search(goal):
        if start_d := _normalize_date(iso_duration.group(1)):
            _set_duration_dates(fields, start_d, iso_duration.group(2), iso_duration.group(3))
    elif len(iso_dates) >= 2:
        fields["start_date"], fields["end_date"] = iso_dates[0], iso_dates[1]
    else:
        # Try explicit "<Month Day> for N days/nights" first (avoids picking a later meeting date as end_date!)
        m_md_dur = _MONTH_DAY_DURATION_RE.search(goal)
        m_md_range = re.search(
            rf"\b({_MONTH_TOKEN_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:to|until|-|–|—)\s*({_MONTH_TOKEN_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
            goal,
            re.IGNORECASE,
        )
        m_zh_range = re.search(r"(\d{1,2})月(\d{1,2})[日号]?\s*(?:到|至|-|~|—)\s*(\d{1,2})月(\d{1,2})[日号]?", goal)
        m_zh_dur = _ZH_DURATION_RE.search(goal)
        duration = re.search(_DURATION, goal, re.IGNORECASE)

        if m_md_dur:
            start_d = _resolve_month_day(_MONTHS[m_md_dur.group(1).lower()], int(m_md_dur.group(2)), today)
            if start_d:
                _set_duration_dates(fields, start_d, m_md_dur.group(3), m_md_dur.group(4))
        elif m_md_range:
            d1 = _resolve_month_day(_MONTHS[m_md_range.group(1).lower()], int(m_md_range.group(2)), today)
            d2 = _resolve_month_day(_MONTHS[m_md_range.group(3).lower()], int(m_md_range.group(4)), d1 or today)
            if d1 and d2:
                fields["start_date"], fields["end_date"] = d1.isoformat(), d2.isoformat()
        elif m_zh_range:
            d1 = _resolve_month_day(int(m_zh_range.group(1)), int(m_zh_range.group(2)), today)
            d2 = _resolve_month_day(int(m_zh_range.group(3)), int(m_zh_range.group(4)), d1 or today)
            if d1 and d2:
                fields["start_date"], fields["end_date"] = d1.isoformat(), d2.isoformat()
        elif m_zh_dur:
            year, month, day, count, unit = m_zh_dur.groups()
            d1 = (_normalize_date(f"{year}-{int(month):02d}-{int(day):02d}") if year
                  else _resolve_month_day(int(month), int(day), today))
            if d1:
                _set_duration_dates(fields, d1, count, unit)
        elif len(iso_dates) == 1:
            d1 = _normalize_date(iso_dates[0])
            if d1:
                fields["start_date"] = d1.isoformat()
                if duration:
                    _set_duration_dates(fields, d1, *duration.groups())
        else:
            # Strip clauses that carry a clock time so event dates aren't mistaken for trip range
            non_event_goal = re.sub(
                rf"{_WEEKDAY_RE}\b{_MONTH_TOKEN_RE}\s+\d{{1,2}}(?:st|nd|rd|th)?[, ]+\s*[01]?\d:[0-5]\d",
                "",
                goal,
                flags=re.IGNORECASE,
            )
            md_matches = re.findall(
                rf"\b({_MONTH_TOKEN_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
                non_event_goal,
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
                if duration:
                    _set_duration_dates(fields, resolved[0], *duration.groups())

    # 4) Rich preferences
    fields["preferences"] = _extract_rule_preferences(goal)

    # 5) Explicit fixed events (dated & timed meetings / visits)
    trip_start = _normalize_date(fields.get("start_date"))
    trip_end = _normalize_date(fields.get("end_date"))
    fields["fixed_events"] = _extract_rule_fixed_events(goal, trip_start, trip_end, today)

    return fields


_ACTIVITY_RE = re.compile(r"\bactivit(?:y|ies)\b|活动", re.I)
_NO_ACTIVITIES_RE = re.compile(
    r"\b(?:no|without|skip|avoid|do not|don't|don’t|not interested in)\b"
    r"(?:\s+\w+){0,4}\s+(?:activit(?:y|ies)|daily visits?|sightseeing|attractions?)\b"
    r"|(?:不要|不用|无需|不需要|不想|不安排|不加|不去)[^，。,.!?！？]{0,8}(?:活动|景点|游览)",
    re.I,
)


def _apply_activity_request(goal: str, draft: TripDraft) -> None:
    """Keep explicit requests and refusals even when the model misses a preference."""
    if _NO_ACTIVITIES_RE.search(goal) or re.search(
        r"\b(?:business|meetings?|flights? and hotel) only\b|纯商务|只(?:开会|安排会议|要机酒)", goal, re.I,
    ):
        draft.preferences = [
            p for p in draft.preferences
            if not re.search(r"activit(?:y|ies)|daily visits?|sightseeing|attraction|city tour|活动|景点|游览", p, re.I)
        ]
        draft.preferences.append("no activities")
    elif _ACTIVITY_RE.search(goal) and "daily visits" not in draft.preferences:
        draft.preferences.append("daily visits")


def _extract_with_explicit_constraints(
    goal: str, data: dict[str, Any], today: date, warnings: list[str],
) -> TripDraft:
    """Apply explicit trip duration and timed commitments at extraction, before review."""
    if _MONTH_DAY_DURATION_RE.search(goal) or _ZH_DURATION_RE.search(goal) or _ISO_DURATION_RE.search(goal):
        # E.g. Dec 20 for three days includes Dec 20, even with a meeting on Dec 21.
        dates = _rule_extract_english(goal, today)
        if dates.get("start_date"):
            data = {**data, "start_date": dates["start_date"], "end_date": dates.get("end_date")}

    draft = _resolve_destination_choice(goal, data, warnings)
    if draft.timezone and _TIME_RANGE_RE.search(goal):
        timed = _extract_rule_fixed_events(goal, draft.start_date, draft.end_date, today)
        explicit = _normalize_fixed_events(timed, draft.timezone, draft.start_date, draft.end_date, warnings)
        for event in explicit:
            existing = next((e for e in draft.fixed_events if e.start_utc == event.start_utc), None)
            if existing is not None:
                existing.end_utc = event.end_utc
                existing.location = existing.location or event.location
            else:
                draft.fixed_events.append(event)
        for i, event in enumerate(draft.fixed_events, 1):
            event.id = f"E-{i:02d}"
    return draft


def _resolve_destination_choice(goal: str, data: dict[str, Any], warnings: list[str]) -> TripDraft:
    # A model may pick one alternative even though the traveller has not chosen.
    cities = {city.canonical for city in CITIES} | {
        alias for city in CITIES for alias in city.aliases if re.search(r"[\u4e00-\u9fff]", alias)
    }
    names = "|".join(re.escape(name) for name in sorted(cities, key=len, reverse=True))
    if re.search(rf"(?:\bto\s+|去|到|飞往)(?:{names})(?:\s+or\s+|\s*或(?:者)?\s*)(?:{names})(?![a-z])",
                 goal, re.IGNORECASE):
        data = {**data, "destination": None, "timezone": None}
        warnings.append("Multiple destinations were mentioned; please select one destination.")
    draft = _validate_extracted_payload(data, warnings)
    draft.preferences = [p for p in draft.preferences if p.casefold() not in {"none", "null", "无"}]
    _apply_activity_request(goal, draft)
    return draft


def extract_goal(
    raw_goal: str,
    *,
    use_llm: bool = True,
    today: date | None = None,
    llm_client: DeepSeekClient | None = None,
) -> ExtractionResult:
    """Extract structured TripDraft from an English or Chinese travel goal."""
    cleaned_goal = _normalize_informal_goal(raw_goal.strip())
    ref_today = today or date.today()
    warnings: list[str] = []

    if use_llm and (llm_client is not None or llm_ready()):
        redacted = redact_text(cleaned_goal)
        client = llm_client or DeepSeekClient()
        try:
            user_prompt = f"Reference date (today): {ref_today.isoformat()}\nTravel request: {redacted}"
            raw_json, _ = client.chat_json(_SYSTEM_PROMPT, user_prompt)
            draft = _extract_with_explicit_constraints(cleaned_goal, raw_json, ref_today, warnings)
            missing = [f for f in REQUIRED_FIELDS if getattr(draft, f) is None]
            return ExtractionResult(
                draft=draft,
                missing_fields=missing,
                extractor="llm",
                warnings=warnings,
            )
        except LlmClientError as exc:
            logger.warning("LLM goal extraction failed (%s), falling back to rules: %s", exc.reason, exc)
            reason_suffix = f" ({exc.reason})" if exc.reason and exc.reason != "error" else ""
            warnings.append(
                f"AI extraction was unavailable{reason_suffix}; used local rule extraction instead."
            )
        finally:
            if llm_client is None:
                client.close()

    fallback_data = _rule_extract_english(cleaned_goal, ref_today)
    draft = _resolve_destination_choice(cleaned_goal, fallback_data, warnings)
    missing = [f for f in REQUIRED_FIELDS if getattr(draft, f) is None]
    return ExtractionResult(
        draft=draft,
        missing_fields=missing,
        extractor="rule_fallback",
        warnings=warnings,
    )


__all__ = ["ExtractionResult", "extract_goal"]
