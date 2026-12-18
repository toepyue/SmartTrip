"""LIVE itinerary enrichment: daily visits, photo spots, hotel-origin transit & preference audit.

Design boundaries (CLAUDE.md):
- Never mutates MOCK baseline itineraries.
- All clock math (departure times, ETA, free-slot windows, overlap/boundary checks) is strictly
  deterministic in Python using ZoneInfo — never delegated to the LLM.
- Strict privacy (NFR-A6): fixed event titles, emails, card numbers and private addresses are
  never sent to the LLM; only public hotel names, destination city, redacted preferences, free
  time windows, and Nominatim public area/landmark labels are shared when model_consent=True.
- Venue opening hours are not queried via paid third-party APIs; requests for opening hours are
  surfaced transparently with a verification reminder.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone as dt_timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.adapters.live.route_live_adapter import LiveRouteAdapter
from app.agent.state import (
    ConfirmedInput,
    Draft,
    FixedEvent,
    Lodging,
    Route,
    Source,
    Transport,
    VersionItem,
)
from app.services.deepseek_client import DeepSeekClient, LlmClientError
from app.services.privacy import redact_text

logger = logging.getLogger(__name__)

DEFAULT_TRANSIT_BUFFER_MIN = 15
SAME_DAY_DIRECT_TRANSFER_HOURS = 3.5
MAX_GEOCODE_CHECKS = 6
MAX_AI_ACTIVITIES_PER_DAY = 3
# Bound optional suggestions in one model request, not the underlying trip.
MAX_ACTIVITY_DATES = 96

_ENRICH_SYSTEM_PROMPT = """You are a precise travel itinerary and local transit assistant for SmartTrip.
You receive:
- destination city, selected public hotel name/area, trip dates and timezone
- deterministic daytime free windows per day (local 24h HH:MM)
- redacted user preferences
- requested_scope: exact flags telling you what the user DID and DID NOT ask for
- transit_legs: hotel-to-venue transit legs that need subway/metro routing guidance

Return ONLY a JSON object with this exact shape:
{
  "activities": [
    {
      "date": "YYYY-MM-DD",
      "start_time": "HH:MM",
      "end_time": "HH:MM",
      "title": string,
      "location": string,
      "category": "photo_spot" | "activity",
      "rationale": string,
      "hotel_subway": {
        "lines": [string],
        "boarding_station": string | null,
        "alighting_station": string | null,
        "transfers": integer,
        "walk_min": integer,
        "steps": [string]
      } | null
    }
  ],
  "transit_guidance": {
    "<source_id>": {
      "mode": "subway" | "walking" | "bus" | "taxi",
      "lines": [string],
      "boarding_station": string | null,
      "alighting_station": string | null,
      "transfers": integer,
      "walk_min": integer,
      "steps": [string]
    }
  }
}

Strict rules:
- Follow requested_scope. When allow_daily_visits is true, suggest one or two distinct, specific local activities on each day with room. Prefer nearby outdoor places with free access and allow travel time. Never add meals unless allow_dining is true.
- If requested_scope.allow_daily_visits is false, DO NOT output any category="activity" items.
- If requested_scope.allow_dining is false, DO NOT output any lunch, dinner, breakfast, cafe, or restaurant items.
- If requested_scope.photo_each_day is true, output AT MOST 1 category="photo_spot" per distinct date that has a free window, and NO other activities unless allow_daily_visits is true.
- If requested_scope.requested_photo_spots > 0 and photo_each_day is false, output EXACTLY requested_scope.requested_photo_spots distinct category="photo_spot" items (when free windows allow).
- If requested_scope.requested_photo_spots == 0 and allow_daily_visits is false and allow_dining is false, return "activities": [].
- Every activity MUST fit strictly inside one of the provided free_windows on its date (no overlap, no outside hours).
- Only suggest real, well-known, reachable locations in the destination city. Keep rationale concise (<= 25 words).
- If requested_scope.prefer_subway is true, populate "hotel_subway" on each activity with realistic subway lines, boarding/alighting stations, transfers, walk_min, and 2-3 concise steps from the hotel; otherwise set hotel_subway to null.
- For every entry in transit_legs, provide realistic local subway/metro guidance in transit_guidance keyed verbatim by its source_id.
- Do NOT fabricate ticket prices or claim real-time verified opening hours.
- Write all text in English."""

_DINING_TITLE_RE = re.compile(
    r"\b(?:lunch|dinner|breakfast|brunch|supper|food\s+hall|dining|restaurant|cafe\s+stop)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PreferenceIntent:
    want_photo_spots: bool = False
    requested_photo_count: int = 0
    photo_each_day: bool = False
    want_daily_visits: bool = False
    want_dining: bool = False
    prefer_subway: bool = False
    want_direct_flight: bool = False
    want_opening_hours: bool = False


@dataclass
class FreeWindow:
    day: str  # YYYY-MM-DD
    start_utc: datetime
    end_utc: datetime
    start_local: str  # HH:MM
    end_local: str  # HH:MM


@dataclass
class EnrichmentResult:
    draft: Draft
    model_calls: int = 0
    cost_usd: str = "0.00"
    ai_error_reason: str | None = None
    unmet_preferences: list[str] = field(default_factory=list)


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None
        return dt.astimezone(dt_timezone.utc)
    except ValueError:
        return None


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")


def _zone(tz_name: str) -> ZoneInfo | dt_timezone:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return dt_timezone.utc


def _local_to_utc(day_str: str, hhmm: str, tz_name: str) -> datetime | None:
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", hhmm.strip())
    if not m:
        return None
    try:
        d = date.fromisoformat(day_str.strip())
        zone = ZoneInfo(tz_name)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    h, minute = int(m.group(1)), int(m.group(2))
    dt0 = datetime(d.year, d.month, d.day, h, minute, tzinfo=zone, fold=0)
    dt1 = datetime(d.year, d.month, d.day, h, minute, tzinfo=zone, fold=1)
    if dt0.astimezone(dt_timezone.utc).astimezone(zone).replace(tzinfo=None) != dt0.replace(tzinfo=None):
        return None
    if dt0.utcoffset() != dt1.utcoffset():
        return None
    return dt0.astimezone(dt_timezone.utc)


def parse_preference_intent(preferences: list[str] | None, trip_days: int) -> PreferenceIntent:
    """Deterministically parse high-level user intents from preferences list."""
    joined = " , ".join(preferences or [])
    lower = joined.casefold()

    want_direct = any(k in lower for k in ("direct flight", "nonstop", "non-stop")) or "直飞" in joined
    want_hours = (
        bool(re.search(r"check\s+.*hours|opening\s+hours", lower))
        or "营业时间" in joined
        or "开放时间" in joined
    )
    prefer_subway = (
        any(k in lower for k in ("subway", "metro", "underground", "tube", "public transit"))
        or "地铁" in joined
        or "公交" in joined
    )
    want_daily = (
        any(k in lower for k in ("daily visit", "sightseeing", "attraction", "city tour", "explore", "daily plan"))
        or "景点" in joined
        or "每日游览" in joined
        or "每日景点" in joined
    )
    want_dining = (
        any(k in lower for k in ("restaurant", "dining", "lunch", "dinner", "breakfast", "food", "cafe"))
        or any(k in joined for k in ("美食", "餐厅", "午饭", "晚饭", "吃"))
    )

    photo_each_day = (
        bool(re.search(r"photo\s*(?:spot|stop)\s+(?:each|every)\s+day", lower))
        or ("每天" in joined and ("摄影" in joined or "拍照" in joined))
    )
    m_num = re.search(r"\b([1-6]|one|two|three|four|five)\s+photo\s*(?:spots?|stops?|locations?)\b", lower)
    m_zh_num = re.search(r"([1-6一二两三四五])\s*个?\s*(?:摄影点|拍照点|机位)", joined)
    word_map = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}

    requested_photo = 0
    if photo_each_day:
        requested_photo = max(1, min(trip_days, 5))
    elif m_num:
        tok = m_num.group(1)
        requested_photo = int(tok) if tok.isdigit() else word_map.get(tok, 2)
    elif m_zh_num:
        tok = m_zh_num.group(1)
        requested_photo = int(tok) if tok.isdigit() else word_map.get(tok, 2)
    elif any(k in lower for k in ("photo spot", "photo stop", "photography")) or any(k in joined for k in ("摄影", "拍照")):
        requested_photo = 2

    # Offer flexible activities by default, but respect a narrow or negative request.
    excluded = bool(re.search(
        r"\b(?:no|skip|without|avoid|don't add|do not add)\s+(?:extra\s+|any\s+)?"
        r"(?:activit(?:y|ies)|sightseeing|visits|tours)\b|\b(?:business|meetings?|flights? and hotel) only\b"
        r"|(?:不要|不需要|无需|不安排|不加|不想)(?:安排|添加)?(?:额外)?(?:活动|景点|游览)|纯商务|只(?:开会|安排会议|要机酒)",
        lower,
    ))
    want_daily = not excluded and (
        want_daily or "活动" in joined or bool(re.search(r"\bactivit(?:y|ies)\b", lower))
        or (not requested_photo and not want_dining)
    )
    return PreferenceIntent(
        want_photo_spots=requested_photo > 0,
        requested_photo_count=requested_photo,
        photo_each_day=photo_each_day,
        want_daily_visits=want_daily,
        want_dining=want_dining,
        prefer_subway=prefer_subway,
        want_direct_flight=want_direct,
        want_opening_hours=want_hours,
    )


def compute_free_windows(
    confirmed: ConfirmedInput,
    items: list[VersionItem],
    *,
    min_window_minutes: int = 90,
) -> list[FreeWindow]:
    """Deterministically compute daytime free slots (09:00–20:30 local) across trip dates."""
    tz = _zone(confirmed.timezone)
    start_d = date.fromisoformat(confirmed.start_date)
    end_d = date.fromisoformat(confirmed.end_date)

    # Identify busy intervals from flights, hotel check-in/out, fixed events, and transit legs.
    checkin_item = next((i for i in items if i.item_id == "hotel_checkin"), None)
    checkout_item = next((i for i in items if i.item_id == "hotel_checkout"), None)
    return_item = next((i for i in items if i.item_id == "return_flight"), None)
    arrival_item = next((i for i in items if i.item_id == "arrival"), None)

    arrival_ready_utc: datetime | None = None
    if checkin_item:
        c_end = _parse_utc(checkin_item.end_utc)
        if c_end:
            arrival_ready_utc = c_end + timedelta(minutes=30)
    elif arrival_item:
        a_end = _parse_utc(arrival_item.end_utc)
        if a_end:
            arrival_ready_utc = a_end + timedelta(minutes=75)

    depart_cutoff_utc: datetime | None = None
    if return_item:
        r_start = _parse_utc(return_item.start_utc)
        if r_start:
            depart_cutoff_utc = r_start - timedelta(minutes=180)
    if checkout_item and depart_cutoff_utc is None:
        co_start = _parse_utc(checkout_item.start_utc)
        if co_start:
            depart_cutoff_utc = co_start

    busy: list[tuple[datetime, datetime]] = []
    for item in items:
        s = _parse_utc(item.start_utc)
        e = _parse_utc(item.end_utc)
        if s is None or e is None:
            continue
        if item.item_id in {"arrival", "hotel_checkin", "hotel_checkout", "return_flight"}:
            busy.append((s - timedelta(minutes=15), e + timedelta(minutes=30)))
        elif item.locked or item.item_type == "fixed_event":
            busy.append((s - timedelta(minutes=30), e + timedelta(minutes=25)))
        elif item.item_type == "transit":
            busy.append((s - timedelta(minutes=10), e + timedelta(minutes=10)))

    windows: list[FreeWindow] = []
    span = (end_d - start_d).days
    # Sample evenly for very long trips, including both ends. Never increment date.max.
    count = min(span + 1, MAX_ACTIVITY_DATES)
    for i in range(count):
        cur = start_d + timedelta(days=i * span // max(1, count - 1))
        try:
            day_start = datetime(cur.year, cur.month, cur.day, 9, 0, tzinfo=tz).astimezone(dt_timezone.utc)
            day_end = datetime(cur.year, cur.month, cur.day, 20, 30, tzinfo=tz).astimezone(dt_timezone.utc)
        except OverflowError:
            # A local instant at a calendar endpoint may not have a representable UTC date.
            continue

        if arrival_ready_utc is not None and arrival_ready_utc > day_start:
            day_start = arrival_ready_utc
        if depart_cutoff_utc is not None and depart_cutoff_utc < day_end:
            day_end = depart_cutoff_utc

        if day_end - day_start >= timedelta(minutes=min_window_minutes):
            # Subtract busy intervals overlapping [day_start, day_end]
            day_busy = sorted(
                [(max(day_start, b0), min(day_end, b1)) for b0, b1 in busy if b1 > day_start and b0 < day_end],
                key=lambda pair: pair[0],
            )
            cursor = day_start
            for b0, b1 in day_busy:
                if b0 - cursor >= timedelta(minutes=min_window_minutes):
                    windows.append(
                        FreeWindow(
                            day=cur.isoformat(),
                            start_utc=cursor,
                            end_utc=b0,
                            start_local=cursor.astimezone(tz).strftime("%H:%M"),
                            end_local=b0.astimezone(tz).strftime("%H:%M"),
                        )
                    )
                cursor = max(cursor, b1)
            if day_end - cursor >= timedelta(minutes=min_window_minutes):
                windows.append(
                    FreeWindow(
                        day=cur.isoformat(),
                        start_utc=cursor,
                        end_utc=day_end,
                        start_local=cursor.astimezone(tz).strftime("%H:%M"),
                        end_local=day_end.astimezone(tz).strftime("%H:%M"),
                    )
                )

    return windows


def _is_tight_same_day_arrival(
    transport: Transport,
    first_event: FixedEvent | None,
    tz_name: str,
) -> bool:
    """Return True when traveller must go directly from Airport -> first_event on arrival day."""
    if first_event is None or not transport.arrive_utc:
        return False
    arr_dt = _parse_utc(transport.arrive_utc)
    ev_dt = _parse_utc(first_event.start_utc)
    if arr_dt is None or ev_dt is None:
        return False
    tz = _zone(tz_name)
    if arr_dt.astimezone(tz).date() != ev_dt.astimezone(tz).date():
        return False
    gap_hours = (ev_dt - arr_dt).total_seconds() / 3600.0
    return gap_hours <= SAME_DAY_DIRECT_TRANSFER_HOURS


def _route_to_source(route: Route) -> Source:
    payload = dict(route.raw) if route.raw else {
        "from": route.from_,
        "to": route.to,
        "duration_min": route.duration_min,
    }
    return Source(
        source_id=route.source_id,
        observed_at=route.observed_at,
        expires_at=route.expires_at,
        mode=route.mode,
        category="route",
        payload=payload,
    )


def _format_transit_title(
    mode: str,
    hotel_name: str,
    to_label: str,
    duration_min: int,
    lines: list[str] | None = None,
) -> str:
    mode_label = {
        "subway": "Subway",
        "walking": "Walk",
        "bus": "Transit",
        "driving": "Car/Taxi",
        "taxi": "Taxi",
    }.get(mode, "Transit")
    if lines and mode == "subway":
        line_str = " / ".join(lines[:3])
        return f"{mode_label} ({line_str}): {hotel_name} → {to_label} (~{duration_min} min)"
    return f"{mode_label}: {hotel_name} → {to_label} (~{duration_min} min)"


def _apply_hotel_origin_routes(
    confirmed: ConfirmedInput,
    draft: Draft,
    transport: Transport,
    lodging: Lodging,
    intent: PreferenceIntent,
    route_adapter: LiveRouteAdapter,
) -> tuple[list[VersionItem], list[Source], list[str], list[dict[str, Any]]]:
    """Compute real Hotel -> Fixed Event transit items & Airport -> Hotel route when applicable.

    Returns (updated_items, updated_sources, updated_assumptions, legs_for_llm_guidance).
    """
    items = list(draft.items)
    sources = list(draft.evidence)
    assumptions = list(draft.validation.assumptions)
    tz = _zone(confirmed.timezone)
    hotel_name = lodging.name or f"Hotel {lodging.source_id}"
    hotel_coords = (
        (lodging.latitude, lodging.longitude)
        if lodging.latitude is not None and lodging.longitude is not None
        else None
    )

    ordered_events = sorted(confirmed.fixed_events, key=lambda fe: fe.start_utc)
    first_event = ordered_events[0] if ordered_events else None
    tight_same_day = _is_tight_same_day_arrival(transport, first_event, confirmed.timezone)

    # 1) When arrival does NOT go straight from Airport -> Event, replace R-EST-AIRPORT with Airport -> Hotel.
    if not tight_same_day:
        airport_hotel_route = route_adapter.estimate_airport_to_hotel(
            confirmed.destination,
            hotel_name,
            hotel_coords=hotel_coords,
            source_id="R-EST-AIRPORT-HOTEL",
        )
        # Replace R-EST-AIRPORT in arrival flight item and sources
        sources = [s for s in sources if s.source_id != "R-EST-AIRPORT"]
        sources.append(_route_to_source(airport_hotel_route))
        assumptions = [
            a for a in assumptions if not a.lower().startswith("airport-to-venue transfer")
        ]
        assumptions.append(
            f"Airport-to-hotel transfer to {hotel_name} ({airport_hotel_route.duration_min} min) is estimated."
        )
        for idx, item in enumerate(items):
            if item.item_id == "arrival":
                new_eids = [eid for eid in item.evidence_ids if eid != "R-EST-AIRPORT"]
                if "R-EST-AIRPORT-HOTEL" not in new_eids:
                    new_eids.append("R-EST-AIRPORT-HOTEL")
                items[idx] = item.model_copy(update={"evidence_ids": new_eids})
                break

        # Also refine hotel_checkin time using actual Airport -> Hotel duration if arrival is late
        arr_dt = _parse_utc(transport.arrive_utc)
        start_d = date.fromisoformat(confirmed.start_date)
        default_checkin = datetime(start_d.year, start_d.month, start_d.day, 15, 0, tzinfo=tz).astimezone(dt_timezone.utc)
        if arr_dt is not None:
            after_arr = arr_dt + timedelta(minutes=max(30, airport_hotel_route.duration_min))
            if after_arr > default_checkin:
                checkout_item = next((i for i in items if i.item_id == "hotel_checkout"), None)
                co_dt = _parse_utc(checkout_item.start_utc) if checkout_item else None
                new_checkin = after_arr
                if co_dt is not None and new_checkin >= co_dt:
                    new_checkin = max(arr_dt, co_dt - timedelta(minutes=30))
                for idx, item in enumerate(items):
                    if item.item_id == "hotel_checkin":
                        items[idx] = item.model_copy(
                            update={
                                "start_utc": _format_utc(new_checkin),
                                "end_utc": _format_utc(new_checkin),
                            }
                        )
                        break

    # 2) For each day's first fixed event departing from the hotel, build a Hotel -> Venue transit leg!
    preferred_mode = "subway" if intent.prefer_subway else "subway"
    legs_for_llm: list[dict[str, Any]] = []
    seen_event_days: set[date] = set()
    checkin_item = next((i for i in items if i.item_id == "hotel_checkin"), None)
    checkin_dt = _parse_utc(checkin_item.end_utc) if checkin_item else None

    for fe in ordered_events:
        ev_start = _parse_utc(fe.start_utc)
        if ev_start is None:
            continue
        ev_day = ev_start.astimezone(tz).date()
        # Skip hotel-origin leg only for the very first event when user goes straight from airport
        if fe.id == (first_event.id if first_event else None) and tight_same_day:
            seen_event_days.add(ev_day)
            continue
        # First event of each day with a concrete venue departs from the hotel
        target_label = (fe.location or "").strip()
        if not target_label:
            continue
        if ev_day in seen_event_days:
            continue
        seen_event_days.add(ev_day)
        geo = route_adapter.geocode_place(target_label, confirmed.destination)
        target_coords = (geo[0], geo[1]) if geo else None
        # Privacy-safe public area label for LLM transit guidance (never fixed_event.title!)
        public_area = (geo[2] if geo and geo[2] else redact_text(target_label))

        source_id = f"R-EST-HOTEL-{fe.id}"
        route = route_adapter.estimate_hotel_to_location(
            confirmed.destination,
            hotel_name,
            target_label,
            hotel_coords=hotel_coords,
            target_coords=target_coords,
            preferred_mode=preferred_mode,
            source_id=source_id,
        )

        # Deterministic departure & arrival clock math (leave = event_start - duration - buffer)
        leave_dt = ev_start - timedelta(minutes=route.duration_min + DEFAULT_TRANSIT_BUFFER_MIN)
        if checkin_dt is not None and leave_dt < checkin_dt and ev_start > checkin_dt:
            leave_dt = checkin_dt
        eta_dt = min(ev_start, leave_dt + timedelta(minutes=route.duration_min))
        if eta_dt <= leave_dt:
            eta_dt = leave_dt + timedelta(minutes=max(5, route.duration_min))

        dep_local = leave_dt.astimezone(tz).strftime("%H:%M")
        arr_local = eta_dt.astimezone(tz).strftime("%H:%M")
        transit_mode = str(route.raw.get("transit_mode") or "subway")

        route.raw["departure_local"] = dep_local
        route.raw["arrival_local"] = arr_local
        route.raw["buffer_min"] = DEFAULT_TRANSIT_BUFFER_MIN
        route.raw["disclaimer"] = "Estimated route from hotel (not live timetable)."

        sources = [s for s in sources if s.source_id != source_id]
        sources.append(_route_to_source(route))

        transit_details: dict[str, Any] = {
            "mode": transit_mode,
            "from_label": f"{hotel_name} (Hotel)",
            "to_label": target_label,
            "departure_local": dep_local,
            "arrival_local": arr_local,
            "duration_min": route.duration_min,
            "buffer_min": DEFAULT_TRANSIT_BUFFER_MIN,
            "distance_km": route.raw.get("distance_km"),
            "walk_min": route.raw.get("walk_minutes"),
            "lines": [],
            "boarding_station": None,
            "alighting_station": None,
            "transfers": None,
            "steps": [],
            "estimated": True,
            "method": route.raw.get("method"),
        }

        items.append(
            VersionItem(
                item_id=f"transit_{fe.id}",
                title=_format_transit_title(transit_mode, hotel_name, target_label, route.duration_min),
                start_utc=_format_utc(leave_dt),
                end_utc=_format_utc(eta_dt),
                tz=confirmed.timezone,
                locked=False,
                evidence_ids=[source_id],
                item_type="transit",
                location=f"{hotel_name} → {target_label}",
                notes=f"Leave hotel at {dep_local}, arrive around {arr_local} ({DEFAULT_TRANSIT_BUFFER_MIN} min buffer before scheduled time).",
                source_badge="ESTIMATED",
                transit_details=transit_details,
            )
        )

        legs_for_llm.append(
            {
                "source_id": source_id,
                "from_hotel": hotel_name,
                "to_area": public_area,
                "distance_km": route.raw.get("distance_km"),
                "estimated_duration_min": route.duration_min,
                "preferred_mode": transit_mode,
            }
        )

    return items, sources, assumptions, legs_for_llm


def _overlaps_any(
    start_utc: datetime,
    end_utc: datetime,
    existing_items: list[VersionItem],
    *,
    buffer_min: int = 15,
) -> bool:
    for item in existing_items:
        s = _parse_utc(item.start_utc)
        e = _parse_utc(item.end_utc)
        if s is None or e is None:
            continue
        pad = timedelta(minutes=buffer_min if (item.locked or item.item_type in {"fixed_event", "flight"}) else 5)
        if start_utc < (e + pad) and (s - pad) < end_utc:
            return True
    return False


# Self-guided outdoor ideas only. These are not admission quotes or verified opening hours.
_WALKS = {
    "london": [
        ("Walk the South Bank from Westminster Bridge to the London Eye", "South Bank"),
        ("Explore Covent Garden and Seven Dials", "Covent Garden"),
        ("Follow the Thames Path from Tower Bridge to City Hall", "More London"),
        ("Walk from Trafalgar Square to St James’s Park", "Westminster"),
        ("Explore the lanes around Carnaby Street", "Soho"),
        ("Walk along the Regent’s Canal towpath", "Little Venice"),
    ],
    "tokyo": [
        ("Explore Asakusa and the Sumida riverside", "Asakusa"),
        ("Walk the tree-lined avenues of Omotesando", "Omotesando"),
        ("Explore the lanes around Shibuya Crossing", "Shibuya"),
        ("Walk around Shinobazu Pond", "Ueno"),
    ],
    "new york": [
        ("Walk the waterfront at Brooklyn Bridge Park", "DUMBO"),
        ("Explore the streets around Washington Square", "Greenwich Village"),
        ("Walk through Central Park to Bethesda Terrace", "Central Park"),
        ("Explore the brownstone streets of Brooklyn Heights", "Brooklyn Heights"),
    ],
    "paris": [
        ("Walk the Seine from Pont Neuf to Pont des Arts", "Île de la Cité"),
        ("Explore the lanes around Place des Vosges", "Le Marais"),
        ("Walk along Canal Saint-Martin", "Canal Saint-Martin"),
    ],
    "singapore": [
        ("Walk the Marina Bay promenade", "Marina Bay"),
        ("Explore the heritage streets around Haji Lane", "Kampong Glam"),
        ("Walk along the Singapore River", "Clarke Quay"),
    ],
}


def _fill_open_days(confirmed: ConfirmedInput, items: list[VersionItem], windows: list[FreeWindow]) -> int:
    """Fill uncovered days within the same guarded windows used for model suggestions."""
    tz = _zone(confirmed.timezone)
    city = confirmed.destination.strip()
    key = city.casefold()
    key = {"伦敦": "london", "东京": "tokyo", "纽约": "new york", "巴黎": "paris",
           "新加坡": "singapore", "lhr": "london", "lon": "london", "nyc": "new york"}.get(key, key)
    choices = list(_WALKS.get(key, []))
    choices += [(title, city) for title in (
        "Explore the streets around your hotel on foot",
        "Take an architecture walk through the city centre",
        "Visit a nearby public square and explore the surrounding lanes",
        "Discover a local shopping street on foot",
        "Take a quiet walk through a neighbourhood park",
        "Explore public art near your accommodation",
        "Walk a new route through the local neighbourhood",
    )]
    covered = set()
    meetings = {}
    used = {item.title.casefold() for item in items}
    for item in items:
        start = _parse_utc(item.start_utc)
        if start is None:
            continue
        day = start.astimezone(tz).date().isoformat()
        if item.item_type in {"activity", "photo_spot"}:
            covered.add(day)
        elif item.locked:
            meetings[day] = item

    # Where AI already populated the itinerary, only fill days with no visit or commitment.
    if covered:
        covered.update(meetings)
    count = 0
    for day in sorted({w.day for w in windows} - covered):
        meeting = meetings.get(day)
        # Prefer a visit after the last appointment. Leave time to travel to/from it.
        # Never squeeze a walk between check-out and the airport transfer.
        for clock in ("10:30", "14:30", "16:30", "12:30", "17:30"):
            start = _local_to_utc(day, clock, confirmed.timezone)
            if start is None:
                continue
            end = start + timedelta(minutes=75)
            if not any(w.day == day and w.start_utc + timedelta(minutes=45) <= start
                       and end + timedelta(minutes=45) <= w.end_utc for w in windows):
                continue
            if _overlaps_any(start, end, items):
                continue
            if meeting and start < (_parse_utc(meeting.end_utc) or end):
                continue
            nearby = meeting and meeting.location
            if nearby:
                location = meeting.location
                if key == "london" and "canary wharf" in location.casefold():
                    title = "Walk the Canary Wharf waterfront at West India Quay"
                else:
                    title = f"Explore the neighbourhood around {location}"
            else:
                if not choices:
                    break
                title, location = choices.pop(0)
            if title.casefold() in used:
                continue
            used.add(title.casefold())
            items.append(VersionItem(
                item_id=f"walk_{day}_{clock.replace(':', '')}", item_type="activity",
                title=title, location=location, source_badge="ESTIMATED", locked=False,
                start_utc=_format_utc(start), end_utc=_format_utc(end), tz=confirmed.timezone,
                evidence_ids=[], notes="Optional self-guided walk. Check access and travel time before leaving.",
            ))
            count += 1
            # A wholly free day gets a morning and an afternoon option.
            if meeting or clock != "10:30":
                break
    return count


def _audit_preferences(
    intent: PreferenceIntent,
    transport: Transport,
    items: list[VersionItem],
    *,
    model_consent: bool,
    llm_available: bool,
    ai_error_reason: str | None,
) -> tuple[list[str], list[str]]:
    """Audit requested preferences against final itinerary; returns (assumption_notes, unmet_keys)."""
    notes: list[str] = []
    unmet: list[str] = []

    if intent.want_direct_flight and transport.stops is not None and transport.stops > 0:
        unmet.append("direct_flight")
        notes.append(
            f"Preference not met (direct flight): No eligible direct flight fit your schedule/budget; "
            f"selected a {transport.stops}-stop flight instead. Ask SmartTrip Agent to adjust dates or budget."
        )

    photo_count = sum(1 for i in items if i.item_type == "photo_spot")
    activity_count = sum(1 for i in items if i.item_type in {"activity", "photo_spot"})

    if intent.want_photo_spots and photo_count < intent.requested_photo_count:
        unmet.append("photo_spots")
        if not model_consent:
            notes.append(
                f"Preference not met ({intent.requested_photo_count} photo spots): AI model assistance was off, "
                "so photo spots were not generated. Enable AI assistance or ask SmartTrip Agent to add photo spots."
            )
        elif not llm_available or ai_error_reason:
            why = f" ({ai_error_reason})" if ai_error_reason else ""
            notes.append(
                f"Preference not met ({intent.requested_photo_count} photo spots): AI recommendations were unavailable{why}. "
                "Retry or ask SmartTrip Agent for alternative photo spots."
            )
        else:
            notes.append(
                f"Partial preference match (photo spots): Scheduled {photo_count} of {intent.requested_photo_count} "
                "requested photo spots within available non-conflicting time windows."
            )

    if intent.want_daily_visits and activity_count == 0:
        unmet.append("daily_visits")
        notes.append("No suitable activity slot was found around flights, transfers and fixed events.")

    if intent.want_opening_hours:
        notes.append(
            "Opening hours note: Live venue/museum opening hours are not connected; "
            "please verify official opening hours before visiting."
        )

    return notes, unmet


def enrich_live_draft(
    confirmed: ConfirmedInput,
    draft: Draft,
    transport: Transport,
    lodging: Lodging,
    *,
    preferences: list[str] | None = None,
    model_consent: bool = False,
    deepseek_client: DeepSeekClient | None = None,
    route_adapter: LiveRouteAdapter | None = None,
    allow_route_network: bool = False,
) -> EnrichmentResult:
    """Enrich a LIVE Draft with hotel-origin transit, AI daily visits/photo spots & preference audit."""
    if transport.mode != "LIVE" and lodging.mode != "LIVE":
        return EnrichmentResult(draft=draft)

    prefs = confirmed.preferences if preferences is None else preferences
    start_d = date.fromisoformat(confirmed.start_date)
    end_d = date.fromisoformat(confirmed.end_date)
    trip_days = (end_d - start_d).days + 1
    intent = parse_preference_intent(prefs, trip_days)

    owns_route = route_adapter is None
    if route_adapter is None:
        if allow_route_network:
            route_adapter = LiveRouteAdapter()
        else:
            # Offline/test-safe adapter using city/coord baselines with zero network calls
            import httpx

            offline = httpx.Client(
                transport=httpx.MockTransport(lambda req: httpx.Response(503)),
                base_url="https://offline.local",
            )
            route_adapter = LiveRouteAdapter(nominatim_client=offline, osrm_client=offline)

    model_calls = 0
    cost_usd = "0.00"
    ai_error_reason: str | None = None

    try:
        items, sources, assumptions, legs_for_llm = _apply_hotel_origin_routes(
            confirmed, draft, transport, lodging, intent, route_adapter
        )
        wants_any_activities = intent.want_photo_spots or intent.want_daily_visits or intent.want_dining
        free_windows = compute_free_windows(confirmed, items) if wants_any_activities else []
        if wants_any_activities and trip_days > MAX_ACTIVITY_DATES:
            assumptions.append(
                "Optional activities are suggested on selected dates across this long trip. "
                "The budget, hotel coverage and fixed events use the full date range."
            )
        should_call_ai = (
            model_consent
            and deepseek_client is not None
            and ((wants_any_activities and bool(free_windows)) or bool(legs_for_llm))
        )

        if should_call_ai:
            hotel_name = lodging.name or f"Hotel {lodging.source_id}"
            payload = {
                "destination": redact_text(confirmed.destination),
                "hotel_name": hotel_name,
                "hotel_area": lodging.zone_name,
                "start_date": confirmed.start_date,
                "end_date": confirmed.end_date,
                "timezone": confirmed.timezone,
                "preferences": [redact_text(p) for p in prefs],
                "requested_scope": {
                    "requested_photo_spots": intent.requested_photo_count,
                    "photo_each_day": intent.photo_each_day,
                    "allow_daily_visits": intent.want_daily_visits,
                    "allow_dining": intent.want_dining,
                    "prefer_subway": intent.prefer_subway,
                },
                "free_windows": [
                    {"date": w.day, "start_local": w.start_local, "end_local": w.end_local}
                    for w in free_windows
                ] if wants_any_activities else [],
                "transit_legs": legs_for_llm,
            }
            try:
                ai_data, cost_usd = deepseek_client.chat_json(
                    _ENRICH_SYSTEM_PROMPT,
                    json.dumps(payload, ensure_ascii=False),
                    temperature=0.2,
                )
                model_calls = 1
            except LlmClientError as exc:
                logger.warning("AI itinerary enrichment failed (%s): %s", exc.reason, exc)
                ai_error_reason = exc.reason
                ai_data = None
            except Exception as exc:
                logger.warning("AI itinerary enrichment unexpected error: %s", exc)
                ai_error_reason = "error"
                ai_data = None

            if isinstance(ai_data, dict):
                # 1) Merge subway/transit step guidance into Hotel -> Venue routes & transit items
                raw_guidance = ai_data.get("transit_guidance")
                if isinstance(raw_guidance, dict):
                    sources_by_id = {s.source_id: s for s in sources}
                    for idx, item in enumerate(items):
                        if item.item_type != "transit" or not item.evidence_ids:
                            continue
                        sid = item.evidence_ids[0]
                        g = raw_guidance.get(sid)
                        if not isinstance(g, dict):
                            continue
                        lines = [str(x).strip() for x in (g.get("lines") or []) if str(x).strip()][:4]
                        boarding = str(g.get("boarding_station") or "").strip() or None
                        alighting = str(g.get("alighting_station") or "").strip() or None
                        transfers = g.get("transfers") if isinstance(g.get("transfers"), int) and g.get("transfers") >= 0 else None
                        walk_min = g.get("walk_min") if isinstance(g.get("walk_min"), int) and g.get("walk_min") >= 0 else None
                        steps = [str(st).strip() for st in (g.get("steps") or []) if str(st).strip()][:5]
                        mode_val = str(g.get("mode") or (item.transit_details or {}).get("mode") or "subway").lower()
                        if mode_val not in {"subway", "walking", "bus", "taxi", "driving"}:
                            mode_val = "subway"

                        td = dict(item.transit_details or {})
                        td.update(
                            {
                                "mode": mode_val,
                                "lines": lines,
                                "boarding_station": boarding,
                                "alighting_station": alighting,
                                "transfers": transfers,
                                "walk_min": walk_min if walk_min is not None else td.get("walk_min"),
                                "steps": steps,
                                "estimated": True,
                            }
                        )
                        to_label = td.get("to_label") or confirmed.destination
                        dur = int(td.get("duration_min") or 25)
                        new_title = _format_transit_title(mode_val, hotel_name, to_label, dur, lines=lines)

                        summary_parts = [f"Leave {td.get('departure_local', '')}"]
                        if boarding and alighting:
                            summary_parts.append(f"{boarding} → {alighting}")
                        if transfers is not None:
                            summary_parts.append("Direct" if transfers == 0 else f"{transfers} transfer{'s' if transfers != 1 else ''}")
                        if td.get("walk_min"):
                            summary_parts.append(f"~{td['walk_min']} min walk")
                        summary_parts.append(f"ETA {td.get('arrival_local', '')} (estimated)")

                        items[idx] = item.model_copy(
                            update={
                                "title": new_title,
                                "notes": " · ".join(p for p in summary_parts if p),
                                "transit_details": td,
                            }
                        )
                        # Mirror subway guidance into the route Source payload for EvidenceDrawer!
                        src = sources_by_id.get(sid)
                        if src is not None:
                            src.payload.update(
                                {
                                    "transit_mode": mode_val,
                                    "lines": lines,
                                    "boarding_station": boarding,
                                    "alighting_station": alighting,
                                    "transfers": transfers,
                                    "walk_minutes": td.get("walk_min"),
                                    "steps": steps,
                                }
                            )

                # 2) Strictly filter & validate AI-suggested activities according to user's explicit request
                raw_acts = ai_data.get("activities") if wants_any_activities else []
                if isinstance(raw_acts, list):
                    tz = _zone(confirmed.timezone)
                    hotel_coords = (
                        (lodging.latitude, lodging.longitude)
                        if lodging.latitude is not None and lodging.longitude is not None
                        else None
                    )
                    per_day_count: dict[str, int] = {}
                    photo_per_day: dict[str, int] = {}
                    total_photo_added = 0
                    geocode_checks = 0
                    added_idx = 0
                    transit_days_covered = {
                        _parse_utc(it.start_utc).astimezone(tz).date().isoformat()
                        for it in items
                        if it.item_type == "transit" and _parse_utc(it.start_utc) is not None
                    }

                    for raw_act in raw_acts:
                        if not isinstance(raw_act, dict):
                            continue
                        day_str = str(raw_act.get("date") or "").strip()
                        st_str = str(raw_act.get("start_time") or "").strip()
                        et_str = str(raw_act.get("end_time") or "").strip()
                        title = str(raw_act.get("title") or "").strip()
                        location = str(raw_act.get("location") or "").strip()
                        cat = str(raw_act.get("category") or "activity").strip().lower()
                        rationale = str(raw_act.get("rationale") or "").strip()

                        if not (day_str and st_str and et_str and title and location):
                            continue

                        # STRICT user-request enforcement: never include unrequested activities or meals!
                        is_photo = cat == "photo_spot"
                        if is_photo and not intent.want_photo_spots:
                            continue
                        if not is_photo and not (intent.want_daily_visits or (intent.want_dining and _DINING_TITLE_RE.search(title))):
                            continue
                        if not intent.want_dining and _DINING_TITLE_RE.search(title):
                            continue
                        if is_photo:
                            if intent.photo_each_day and photo_per_day.get(day_str, 0) >= 1:
                                continue
                            if not intent.photo_each_day and total_photo_added >= intent.requested_photo_count:
                                continue
                        if per_day_count.get(day_str, 0) >= MAX_AI_ACTIVITIES_PER_DAY:
                            continue
                        try:
                            ev_d = date.fromisoformat(day_str)
                        except ValueError:
                            continue
                        if not (start_d <= ev_d <= end_d):
                            continue
                        s_utc = _local_to_utc(day_str, st_str, confirmed.timezone)
                        e_utc = _local_to_utc(day_str, et_str, confirmed.timezone)
                        if s_utc is None or e_utc is None or e_utc <= s_utc:
                            continue
                        # The model may ignore the arrival, checkout or locked-event limits.
                        if not any(w.start_utc <= s_utc and e_utc <= w.end_utc for w in free_windows):
                            continue
                        if _overlaps_any(s_utc, e_utc, items):
                            continue

                        target_coords: tuple[float, float] | None = None
                        if allow_route_network and geocode_checks < MAX_GEOCODE_CHECKS:
                            geocode_checks += 1
                            geo = route_adapter.geocode_place(location, confirmed.destination)
                            if geo is not None:
                                target_coords = (geo[0], geo[1])

                        item_type = "photo_spot" if is_photo else "activity"
                        note_text = rationale
                        if intent.want_opening_hours and any(
                            kw in (title + " " + location).casefold()
                            for kw in ("museum", "gallery", "palace", "tower", "observatory", "cathedral")
                        ):
                            suffix = "Opening hours are not live-verified; confirm before visiting."
                            note_text = f"{note_text} {suffix}".strip() if note_text else suffix

                        added_idx += 1
                        per_day_count[day_str] = per_day_count.get(day_str, 0) + 1
                        if is_photo:
                            photo_per_day[day_str] = photo_per_day.get(day_str, 0) + 1
                            total_photo_added += 1

                        # If user explicitly asked for subway route from hotel and this day doesn't have one yet,
                        # attach a real Hotel -> Activity transit card with deterministic leave time!
                        if intent.prefer_subway and day_str not in transit_days_covered:
                            act_route_id = f"R-EST-HOTEL-{item_type.upper()}-{added_idx:02d}"
                            act_route = route_adapter.estimate_hotel_to_location(
                                confirmed.destination,
                                hotel_name,
                                location,
                                hotel_coords=hotel_coords,
                                target_coords=target_coords,
                                preferred_mode="subway",
                                source_id=act_route_id,
                            )
                            leave_dt = s_utc - timedelta(minutes=act_route.duration_min + DEFAULT_TRANSIT_BUFFER_MIN)
                            eta_dt = leave_dt + timedelta(minutes=act_route.duration_min)
                            if (any(w.start_utc <= leave_dt and eta_dt <= w.end_utc for w in free_windows)
                                    and not _overlaps_any(leave_dt, eta_dt, items, buffer_min=0)):
                                dep_local = leave_dt.astimezone(tz).strftime("%H:%M")
                                arr_local = eta_dt.astimezone(tz).strftime("%H:%M")
                                sub = raw_act.get("hotel_subway") if isinstance(raw_act.get("hotel_subway"), dict) else {}
                                sub_lines = [str(x).strip() for x in (sub.get("lines") or []) if str(x).strip()][:4]
                                sub_board = str(sub.get("boarding_station") or "").strip() or None
                                sub_alight = str(sub.get("alighting_station") or "").strip() or None
                                sub_transfers = sub.get("transfers") if isinstance(sub.get("transfers"), int) and sub.get("transfers") >= 0 else None
                                sub_walk = sub.get("walk_min") if isinstance(sub.get("walk_min"), int) and sub.get("walk_min") >= 0 else act_route.raw.get("walk_minutes")
                                sub_steps = [str(st).strip() for st in (sub.get("steps") or []) if str(st).strip()][:4]
                                t_mode = str(act_route.raw.get("transit_mode") or "subway")

                                act_route.raw.update(
                                    {
                                        "departure_local": dep_local,
                                        "arrival_local": arr_local,
                                        "buffer_min": DEFAULT_TRANSIT_BUFFER_MIN,
                                        "lines": sub_lines,
                                        "boarding_station": sub_board,
                                        "alighting_station": sub_alight,
                                        "transfers": sub_transfers,
                                        "walk_minutes": sub_walk,
                                        "steps": sub_steps,
                                        "disclaimer": "Estimated route from hotel (not live timetable).",
                                    }
                                )
                                sources.append(_route_to_source(act_route))
                                transit_days_covered.add(day_str)
                                items.append(
                                    VersionItem(
                                        item_id=f"transit_{item_type}_{added_idx:02d}",
                                        title=_format_transit_title(t_mode, hotel_name, location, act_route.duration_min, lines=sub_lines),
                                        start_utc=_format_utc(leave_dt),
                                        end_utc=_format_utc(eta_dt),
                                        tz=confirmed.timezone,
                                        locked=False,
                                        evidence_ids=[act_route_id],
                                        item_type="transit",
                                        location=f"{hotel_name} → {location}",
                                        notes=f"Leave hotel at {dep_local}, arrive around {arr_local} (estimated).",
                                        source_badge="ESTIMATED",
                                        transit_details={
                                            "mode": t_mode,
                                            "from_label": f"{hotel_name} (Hotel)",
                                            "to_label": location,
                                            "departure_local": dep_local,
                                            "arrival_local": arr_local,
                                            "duration_min": act_route.duration_min,
                                            "buffer_min": DEFAULT_TRANSIT_BUFFER_MIN,
                                            "distance_km": act_route.raw.get("distance_km"),
                                            "walk_min": sub_walk,
                                            "lines": sub_lines,
                                            "boarding_station": sub_board,
                                            "alighting_station": sub_alight,
                                            "transfers": sub_transfers,
                                            "steps": sub_steps,
                                            "estimated": True,
                                            "method": act_route.raw.get("method"),
                                        },
                                    )
                                )

                        items.append(
                            VersionItem(
                                item_id=f"{item_type}_{added_idx:02d}",
                                title=title,
                                start_utc=_format_utc(s_utc),
                                end_utc=_format_utc(e_utc),
                                tz=confirmed.timezone,
                                locked=False,
                                evidence_ids=[],
                                item_type=item_type,
                                location=location,
                                notes=note_text or None,
                                source_badge="AI_SUGGESTED",
                            )
                        )

                    if added_idx > 0:
                        assumptions.append(
                            "Suggested spots/activities marked AI Suggested are AI recommendations "
                            "(not pre-booked; verify local venue hours and admission on site)."
                        )

        if intent.want_daily_visits and _fill_open_days(confirmed, items, free_windows):
            assumptions.append(
                "Suggested walks use local planning rules. Check access and transport before leaving. "
                "Optional admission and extra travel expenses are excluded from the budget."
            )

        pref_notes, unmet = _audit_preferences(
            intent,
            transport,
            items,
            model_consent=model_consent,
            llm_available=deepseek_client is not None,
            ai_error_reason=ai_error_reason,
        )
        for note in pref_notes:
            if note not in assumptions:
                assumptions.append(note)

        items.sort(key=lambda it: it.start_utc)
        new_validation = draft.validation.model_copy(update={"assumptions": assumptions})
        new_draft = Draft(items=items, validation=new_validation, evidence=sources)
        return EnrichmentResult(
            draft=new_draft,
            model_calls=model_calls,
            cost_usd=cost_usd,
            ai_error_reason=ai_error_reason,
            unmet_preferences=unmet,
        )
    finally:
        if owns_route:
            route_adapter.close()


__all__ = [
    "EnrichmentResult",
    "FreeWindow",
    "PreferenceIntent",
    "compute_free_windows",
    "enrich_live_draft",
    "parse_preference_intent",
]
