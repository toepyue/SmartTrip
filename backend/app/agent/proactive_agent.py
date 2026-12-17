"""Proactive Agent state machine & deterministic conflict diagnosis (Slide 5).

Implements the full interactive loop:
  User input -> Understand & merge context (preserving confirmed locked events) ->
  Missing required info? -> Proactively ask -> Wait & merge ->
  Plan (flights, hotels, daily visits/photo spots, hotel-origin transit) ->
  Budget/Schedule/Preference feasible? ->
    No -> Explain exact deterministic Decimal/ZoneInfo breakdown + structured adjustment options ->
    Yes -> Present summary & ask satisfaction ->
      Not satisfied -> Ask what to adjust -> Replan (new version, preserving accepted version) ->
      Satisfied -> Atomic accept & save final itinerary.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.adapters.live.cities import infer_timezone
from app.api.trip_inputs import REQUIRED_FIELDS, SUPPORTED_CURRENCIES, TripDraft
from app.services.deepseek_client import DeepSeekClient
from app.services.goal_extractor import extract_goal

_FIELD_LABELS_ZH = {
    "origin": "出发城市",
    "destination": "目的地",
    "start_date": "出发日期",
    "end_date": "返程日期",
    "timezone": "目的地时区",
    "budget_amount": "预算金额",
    "currency": "预算币种",
}

_FIELD_LABELS_EN = {
    "origin": "origin city",
    "destination": "destination",
    "start_date": "start date",
    "end_date": "end date",
    "timezone": "destination timezone",
    "budget_amount": "budget amount",
    "currency": "currency",
}


def detect_language(text: str | None, fallback: str = "en") -> str:
    """Detect Chinese vs English from user text; preserve current language if neutral."""
    if not text:
        return fallback
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in text if ("a" <= ch.lower() <= "z"))
    if cjk >= 2 or (cjk > 0 and cjk >= latin):
        return "zh"
    if latin >= 3:
        return "en"
    return fallback


def _dec(val: Any, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None:
        return default
    try:
        return Decimal(str(val))
    except InvalidOperation:
        return default


def format_money(amount: Decimal, currency: str) -> str:
    """Format Decimal amount with thousands separator (no float!)."""
    q = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    neg = q < 0
    abs_q = abs(q)
    whole, _, frac = format(abs_q, "f").partition(".")
    grouped = f"{int(whole):,}"
    sign = "-" if neg else ""
    return f"{sign}{currency} {grouped}.{frac}"


def _round_up_budget(total: Decimal) -> str:
    """Round total up to the next clean 100-unit step (Decimal only)."""
    step = Decimal("100")
    rounded = (total / step).to_integral_value(rounding=ROUND_CEILING) * step
    return format(rounded.quantize(Decimal("0.01")), "f")


def empty_draft() -> dict[str, Any]:
    return {
        "origin": None,
        "destination": None,
        "start_date": None,
        "end_date": None,
        "timezone": None,
        "budget_amount": None,
        "currency": None,
        "preferences": [],
        "fixed_events": [],
    }


def normalize_draft(raw: dict[str, Any] | None) -> dict[str, Any]:
    base = empty_draft()
    if not isinstance(raw, dict):
        return base
    for key in ("origin", "destination", "start_date", "end_date", "timezone", "budget_amount", "currency"):
        val = raw.get(key)
        if val is not None and str(val).strip():
            base[key] = str(val).strip()
    if base["destination"] and not base["timezone"]:
        inferred = infer_timezone(base["destination"])
        if inferred:
            base["timezone"] = inferred
    if isinstance(raw.get("preferences"), list):
        seen: set[str] = set()
        prefs: list[str] = []
        for p in raw["preferences"]:
            text = str(p or "").strip()
            if text and text.casefold() not in seen:
                seen.add(text.casefold())
                prefs.append(text)
        base["preferences"] = prefs
    if isinstance(raw.get("fixed_events"), list):
        base["fixed_events"] = [dict(ev) for ev in raw["fixed_events"] if isinstance(ev, dict)]
    return base


def missing_required_fields(draft: dict[str, Any]) -> list[str]:
    missing = [f for f in REQUIRED_FIELDS if not draft.get(f)]
    if "start_date" not in missing and "end_date" not in missing:
        try:
            d1 = date.fromisoformat(str(draft["start_date"]))
            d2 = date.fromisoformat(str(draft["end_date"]))
            if not (0 <= (d2 - d1).days <= 6):
                missing.append("end_date")
        except ValueError:
            missing.extend(["start_date", "end_date"])
    return list(dict.fromkeys(missing))


def _fixed_event_dates(draft: dict[str, Any]) -> list[date]:
    tz_name = draft.get("timezone") or "UTC"
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = dt_timezone.utc
    dates: list[date] = []
    for ev in draft.get("fixed_events") or []:
        s = ev.get("start_utc")
        if not s:
            continue
        try:
            dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
            dates.append(dt.astimezone(zone).date())
        except ValueError:
            pass
    return dates


def merge_draft_from_text(
    existing: dict[str, Any],
    user_text: str,
    *,
    use_llm: bool = True,
    llm_client: DeepSeekClient | None = None,
    today: date | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Extract new info from user message and merge into existing draft without dropping locked events."""
    draft = normalize_draft(existing)
    extracted = extract_goal(user_text, use_llm=use_llm, today=today, llm_client=llm_client)
    new_d = extracted.draft.model_dump(mode="json")
    warnings = list(extracted.warnings)

    # A single return date supplements an existing departure.
    if (draft.get("start_date") and new_d.get("start_date") and not new_d.get("end_date")
            and not new_d.get("origin") and not new_d.get("destination")
            and re.match(r"^(?:return(?:ing)?|back|返程|回来|回程)", user_text.strip(), re.I)):
        new_d["end_date"] = new_d.pop("start_date")

    # Merge scalar fields when newly supplied
    for key in ("origin", "destination", "start_date", "end_date", "timezone", "budget_amount", "currency"):
        if new_d.get(key):
            draft[key] = new_d[key]

    # Also handle short standalone answers like "CNY 15000" or "25000" when budget was missing
    if not draft.get("budget_amount") or re.search(r"(?:预算|budget)\s*(?:提高到|改为|调整为|to|is)?\s*[0-9,]+", user_text, re.IGNORECASE):
        m_num = re.search(r"(?<![0-9:-])([0-9]{3,}(?:,[0-9]{3})*(?:\.[0-9]+)?)(?![0-9:-])", user_text)
        if m_num and not new_d.get("budget_amount"):
            # Only treat bare number as budget if budget is missing or user explicitly mentioned budget
            if (not draft.get("budget_amount")) or any(k in user_text.lower() for k in ("budget", "预算", "提高", "元", "cny", "usd", "eur", "gbp")):
                raw_n = m_num.group(1).replace(",", "")
                try:
                    val = Decimal(raw_n)
                    if val > 0:
                        draft["budget_amount"] = format(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")
                except InvalidOperation:
                    pass

    if draft.get("destination") and not draft.get("timezone"):
        inferred = infer_timezone(draft["destination"])
        if inferred:
            draft["timezone"] = inferred

    # Merge preferences (union, keeping existing unless user explicitly relaxes direct flight)
    lower = user_text.lower()
    prefs = list(draft.get("preferences") or [])
    if any(k in lower for k in ("accept stop", "more stops", "layover ok", "connecting ok")) or "接受中转" in user_text or "可以中转" in user_text:
        prefs = [p for p in prefs if p.lower() not in {"direct flight", "nonstop", "non-stop"}]
        if "flexible stops" not in {p.lower() for p in prefs}:
            prefs.append("flexible stops")

    existing_pref_keys = {p.casefold() for p in prefs}
    for p in new_d.get("preferences") or []:
        if p.casefold() not in existing_pref_keys:
            prefs.append(p)
            existing_pref_keys.add(p.casefold())

    # If user wrote a custom modification request that didn't trigger structured fields (e.g. "add street food"),
    # retain it as a preference hint so planning/replan reflects it.
    extracted_anything = any(new_d.get(k) for k in ("origin", "destination", "start_date", "end_date", "budget_amount", "currency")) or bool(new_d.get("preferences")) or bool(new_d.get("fixed_events"))
    cleaned_msg = user_text.strip()
    if not extracted_anything and 2 <= len(cleaned_msg) <= 120:
        if cleaned_msg.casefold() not in existing_pref_keys:
            prefs.append(cleaned_msg)
    draft["preferences"] = prefs

    # Merge fixed events strictly preserving all previously confirmed locked events!
    existing_events = list(draft.get("fixed_events") or [])
    existing_slots = {(e.get("start_utc"), e.get("end_utc")) for e in existing_events}
    next_idx = len(existing_events) + 1
    for ev in new_d.get("fixed_events") or []:
        slot = (ev.get("start_utc"), ev.get("end_utc"))
        if slot not in existing_slots:
            ev_copy = dict(ev)
            ev_copy["id"] = f"E-{next_idx:02d}"
            ev_copy["locked"] = True
            existing_events.append(ev_copy)
            existing_slots.add(slot)
            next_idx += 1
    draft["fixed_events"] = existing_events

    return draft, warnings


def apply_quick_action(
    existing: dict[str, Any],
    action_id: str,
    payload: dict[str, Any] | None,
    lang: str,
) -> tuple[dict[str, Any], str, bool]:
    """Apply a structured quick-action button click to the draft.

    Returns (updated_draft, assistant_acknowledgement_or_prompt, should_replan_now).
    Always preserves confirmed locked fixed_events!
    """
    draft = normalize_draft(existing)
    data = payload or {}
    prefs = list(draft.get("preferences") or [])
    pref_keys = {p.casefold() for p in prefs}

    if action_id == "lower_hotel_tier":
        prefs = [p for p in prefs if "shorter commute" not in p.casefold()]
        if "lower hotel tier" not in pref_keys:
            prefs.append("lower hotel tier")
        draft["preferences"] = prefs
        msg = (
            "好的，已调整为优先选择更实惠的酒店档次，保留你的其他需求和已确认固定日程，正在重新规划…"
            if lang == "zh"
            else "Got it — prioritizing a more affordable hotel tier while keeping your other preferences and locked events. Replanning now…"
        )
        return draft, msg, True

    if action_id == "accept_more_stops":
        prefs = [p for p in prefs if p.casefold() not in {"direct flight", "nonstop", "non-stop"}]
        if "flexible stops" not in {p.casefold() for p in prefs}:
            prefs.append("flexible stops")
        draft["preferences"] = prefs
        msg = (
            "好的，已放宽直飞限制、接受更多中转航班以降低机票成本，正在保留固定日程并重新搜索…"
            if lang == "zh"
            else "Relaxed the direct-flight constraint to allow connecting flights while keeping your locked events. Replanning now…"
        )
        return draft, msg, True

    if action_id == "increase_budget":
        raw_amt = data.get("budget_amount")
        if raw_amt is not None and str(raw_amt).strip():
            cleaned = re.sub(r"[,\s]", "", str(raw_amt).strip())
            try:
                val = Decimal(cleaned)
                if val > 0:
                    draft["budget_amount"] = format(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")
                    cur = draft.get("currency") or "CNY"
                    msg = (
                        f"已将预算调整为 {format_money(val, cur)}，保留原有偏好与固定日程，正在重新校验并规划…"
                        if lang == "zh"
                        else f"Updated your budget to {format_money(val, cur)} while keeping all preferences and locked events. Replanning now…"
                    )
                    return draft, msg, True
            except InvalidOperation:
                pass
        prompt = (
            "请输入你希望调整后的新预算金额（例如：25000）。"
            if lang == "zh"
            else "Please enter your new budget amount (e.g. 25000)."
        )
        return draft, prompt, False

    if action_id == "shorten_trip":
        if draft.get("start_date") and draft.get("end_date"):
            start_d = date.fromisoformat(draft["start_date"])
            end_d = date.fromisoformat(draft["end_date"])
            if (end_d - start_d).days >= 2:
                candidate_end = end_d - timedelta(days=1)
                ev_dates = _fixed_event_dates(draft)
                if ev_dates and candidate_end < max(ev_dates):
                    msg = (
                        f"无法直接缩短返程日期，因为你在 {max(ev_dates).isoformat()} 有已确认的固定日程（LOCKED）。"
                        "如果你想调整出发日期或修改日程，请直接告诉我新的日期范围。"
                        if lang == "zh"
                        else f"Cannot shorten the end date past your locked event on {max(ev_dates).isoformat()}. "
                        "Let me know a new date range if you'd like to shift the start date instead."
                    )
                    return draft, msg, False
                draft["end_date"] = candidate_end.isoformat()
                new_days = (candidate_end - start_d).days + 1
                msg = (
                    f"已将行程缩短为 {new_days} 天（{draft['start_date']} 至 {draft['end_date']}），保留所有固定日程，正在重新搜索…"
                    if lang == "zh"
                    else f"Shortened the trip to {new_days} days ({draft['start_date']} to {draft['end_date']}), keeping all locked events. Replanning now…"
                )
                return draft, msg, True
        msg = (
            "当前行程天数已经较短，建议通过降低酒店档次、接受中转或提高预算来优化。"
            if lang == "zh"
            else "Your trip is already short; try lowering hotel tier, accepting more stops, or increasing budget."
        )
        return draft, msg, False

    if action_id == "shift_start_earlier":
        if draft.get("start_date") and draft.get("end_date"):
            start_d = date.fromisoformat(draft["start_date"])
            end_d = date.fromisoformat(draft["end_date"])
            if (end_d - start_d).days < 6:
                new_start = start_d - timedelta(days=1)
                draft["start_date"] = new_start.isoformat()
                msg = (
                    f"已将出发日期提前 1 天至 {draft['start_date']}，为固定日程留出更充裕的抵达时间，正在重新规划…"
                    if lang == "zh"
                    else f"Shifted departure 1 day earlier to {draft['start_date']} to allow comfortable arrival before your locked event. Replanning now…"
                )
                return draft, msg, True
        msg = (
            "行程已达到 7 天上限，请直接输入新的出发与返程日期（1–7 天）。"
            if lang == "zh"
            else "Trip is already at the 7-day maximum. Please enter new start and end dates (1–7 days)."
        )
        return draft, msg, False

    if action_id == "adjust_dates":
        s_raw = str(data.get("start_date") or "").strip()
        e_raw = str(data.get("end_date") or "").strip()
        if s_raw and e_raw:
            try:
                d1, d2 = date.fromisoformat(s_raw), date.fromisoformat(e_raw)
                if 0 <= (d2 - d1).days <= 6:
                    ev_dates = _fixed_event_dates(draft)
                    if ev_dates and (min(ev_dates) < d1 or max(ev_dates) > d2):
                        msg = (
                            f"新日期 {s_raw} 至 {e_raw} 未覆盖已确认的固定日程日期（{min(ev_dates).isoformat()}–{max(ev_dates).isoformat()}），"
                            "请确保新日期包含所有固定日程。"
                            if lang == "zh"
                            else f"Dates {s_raw} to {e_raw} do not cover your locked events ({min(ev_dates).isoformat()}–{max(ev_dates).isoformat()}). Please choose dates covering them."
                        )
                        return draft, msg, False
                    draft["start_date"] = s_raw
                    draft["end_date"] = e_raw
                    msg = (
                        f"已将出行日期调整为 {s_raw} 至 {e_raw}，保留其他需求与固定日程，正在重新搜索…"
                        if lang == "zh"
                        else f"Updated travel dates to {s_raw} – {e_raw} while keeping your other preferences and locked events. Replanning now…"
                    )
                    return draft, msg, True
            except ValueError:
                pass
        msg = (
            "请提供新的出发日期和返程日期（例如：2027-01-19 到 2027-01-22，1–7 天）。"
            if lang == "zh"
            else "Please provide your new start and end dates (e.g. 2027-01-19 to 2027-01-22, 1–7 days)."
        )
        return draft, msg, False

    if action_id == "add_photo_spots":
        if not any("photo" in p.casefold() or "摄影" in p for p in prefs):
            prefs.append("2 photo spots")
        if "daily visits" not in {p.casefold() for p in prefs}:
            prefs.append("daily visits")
        draft["preferences"] = prefs
        msg = (
            "好的，已加入每日游览与 2 个摄影点需求，正在为你重新生成完整行程…"
            if lang == "zh"
            else "Added daily visits and 2 photo spots to your preferences. Replanning now…"
        )
        return draft, msg, True

    if action_id == "set_currency":
        cur = str(data.get("currency") or "").strip().upper()
        if cur in SUPPORTED_CURRENCIES:
            draft["currency"] = cur
            return draft, (f"已选择币种 {cur}。" if lang == "zh" else f"Set currency to {cur}."), False

    prompt = (
        "请直接告诉我你希望调整的部分（例如预算、日期、想去的景点/摄影点或交通方式），我会保留已确认的固定日程。"
        if lang == "zh"
        else "Tell me what you'd like to adjust (budget, dates, photo spots, hotel, or transit). I will preserve your confirmed locked events."
    )
    return draft, prompt, False


def build_missing_info_message(draft: dict[str, Any], missing: list[str], lang: str) -> dict[str, Any]:
    """Build a proactive Agent follow-up message asking only for missing required fields."""
    labels = _FIELD_LABELS_ZH if lang == "zh" else _FIELD_LABELS_EN
    missing_readable = [labels.get(f, f) for f in missing]

    known_bits: list[str] = []
    if draft.get("origin") and draft.get("destination"):
        known_bits.append(f"{draft['origin']} → {draft['destination']}")
    elif draft.get("destination"):
        known_bits.append(str(draft["destination"]))
    if draft.get("start_date") and draft.get("end_date"):
        known_bits.append(f"{draft['start_date']} ~ {draft['end_date']}")
    if draft.get("budget_amount") and draft.get("currency"):
        known_bits.append(f"{draft['currency']} {draft['budget_amount']}")
    if draft.get("fixed_events"):
        cnt = len(draft["fixed_events"])
        known_bits.append(f"{cnt} 项固定日程" if lang == "zh" else f"{cnt} locked event(s)")

    if lang == "zh":
        prefix = f"我已记录：{' · '.join(known_bits)}。\n" if known_bits else ""
        content = (
            f"{prefix}为了开始查询真实航班、酒店并生成完整每日行程，还需要你补充：**{'、'.join(missing_readable)}**。\n"
            "你可以直接用一句话回复我（例如：“从上海出发，2027-01-18 到 2027-01-22，预算 20000 元，推荐 2 个摄影点”）。"
        )
    else:
        prefix = f"Captured so far: {' · '.join(known_bits)}.\n" if known_bits else ""
        content = (
            f"{prefix}Before I search live flights, hotels and build your daily itinerary, please provide: "
            f"**{', '.join(missing_readable)}**.\n"
            "You can reply naturally in one sentence (e.g. 'From Shanghai, 2027-01-18 to 2027-01-22, budget 20000 CNY')."
        )

    options: list[dict[str, Any]] = []
    if "currency" in missing and draft.get("budget_amount"):
        for cur in ("CNY", "USD", "EUR", "GBP"):
            options.append({"id": "set_currency", "icon": "💱", "label": cur, "kind": "instant", "payload": {"currency": cur}})

    return {
        "role": "assistant",
        "kind": "collect_info",
        "content": content,
        "missing_fields": missing,
        "options": options,
    }


def build_ready_to_plan_message(draft: dict[str, Any], lang: str) -> dict[str, Any]:
    """Confirm complete inputs and offer immediate planning."""
    known = f"{draft['origin']} → {draft['destination']} ({draft['start_date']} – {draft['end_date']}, {draft['currency']} {draft['budget_amount']})"
    prefs = draft.get("preferences") or []
    ev_cnt = len(draft.get("fixed_events") or [])
    if lang == "zh":
        pref_txt = f"\n偏好：{', '.join(prefs)}" if prefs else ""
        ev_txt = f"\n已锁定固定日程：{ev_cnt} 项" if ev_cnt else ""
        content = f"关键信息已齐全：{known}{pref_txt}{ev_txt}\n点击下方按钮即可立即查询航班、酒店、景点与路线，并生成经确定性校验的完整行程。"
        options = [
            {"id": "run_plan", "icon": "🚀", "label": "立即生成完整行程", "kind": "plan"},
            {"id": "custom", "icon": "✏️", "label": "继续补充需求", "kind": "focus_input"},
        ]
    else:
        pref_txt = f"\nPreferences: {', '.join(prefs)}" if prefs else ""
        ev_txt = f"\nLocked events: {ev_cnt}" if ev_cnt else ""
        content = f"All required details are ready: {known}{pref_txt}{ev_txt}\nClick below to fetch quotes and generate your validated daily itinerary."
        options = [
            {"id": "run_plan", "icon": "🚀", "label": "Generate full itinerary", "kind": "plan"},
            {"id": "custom", "icon": "✏️", "label": "Add more details", "kind": "focus_input"},
        ]
    return {
        "role": "assistant",
        "kind": "ready_to_plan",
        "content": content,
        "options": options,
    }


def diagnose_version(confirmed: dict[str, Any], version: dict[str, Any], lang: str) -> tuple[str, dict[str, Any]]:
    """Deterministically diagnose a candidate Version and produce a Proactive Agent message.

    Returns (stage, message_dict). ALL numbers come strictly from Decimal calculation reports!
    """
    validation = version.get("validation") or {}
    status = validation.get("status", "Needs attention")
    reasons: list[str] = list(validation.get("reasons") or [])
    assumptions: list[str] = list(validation.get("assumptions") or [])
    budget = validation.get("budget") or {}
    schedule = validation.get("schedule") or {}
    items: list[dict[str, Any]] = list(version.get("items") or [])

    cur = budget.get("base_currency") or confirmed.get("currency") or "CNY"
    confirmed_budget = _dec(confirmed.get("budget_amount"))
    grand_total = _dec(budget.get("grand_total")) if budget.get("grand_total") is not None else None
    headroom = _dec(budget.get("headroom")) if budget.get("headroom") is not None else None
    cat_totals = budget.get("category_totals") or {}

    nights = 1
    try:
        nights = max(
            1,
            (date.fromisoformat(str(confirmed["end_date"])) - date.fromisoformat(str(confirmed["start_date"]))).days,
        )
    except (KeyError, ValueError):
        pass

    # 1) OVER BUDGET conflict (exact Slide 5 deterministic breakdown!)
    is_over_budget = budget.get("error_code") == "OVER_BUDGET" or (headroom is not None and headroom < 0)
    if is_over_budget and grand_total is not None:
        over_by = (grand_total - confirmed_budget).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        flight_cost = _dec(cat_totals.get("transport"))
        lodging_cost = _dec(cat_totals.get("lodging"))
        meals_cost = _dec(cat_totals.get("meals"))
        cont_cost = _dec(cat_totals.get("contingency"))
        remaining_for_lodging = (confirmed_budget - flight_cost - meals_cost - cont_cost).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        suggested_budget = _round_up_budget(grand_total)

        if lang == "zh":
            content = (
                f"你的预算是 {format_money(confirmed_budget, cur)}，目前这套行程预计需要 {format_money(grand_total, cur)}，"
                f"超出预算 {format_money(over_by, cur)}。\n"
                f"当前机票费用为 {format_money(flight_cost, cur)}，扣除餐饮和应急费用（{format_money(meals_cost + cont_cost, cur)}）后，"
                f"仅剩 {format_money(remaining_for_lodging, cur)} 用于 {nights} 晚住宿及其他交通支出（当前酒店为 {format_money(lodging_cost, cur)}）。\n"
                "你愿意放宽哪些条件？我可以帮你重新搜索：\n"
                "我会保留其他旅行需求和已经确认的固定日程。"
            )
            options = [
                {"id": "lower_hotel_tier", "icon": "🏨", "label": "降低酒店档次", "kind": "instant"},
                {"id": "accept_more_stops", "icon": "✈️", "label": "接受更多中转", "kind": "instant"},
                {"id": "adjust_dates", "icon": "📅", "label": "调整出行日期", "kind": "input_dates"},
                {"id": "shorten_trip", "icon": "🗓️", "label": "缩短旅行天数", "kind": "instant"},
                {
                    "id": "increase_budget",
                    "icon": "💰",
                    "label": f"提高预算至 {format_money(_dec(suggested_budget), cur)}",
                    "kind": "input_budget",
                    "suggested_value": suggested_budget,
                },
                {"id": "custom", "icon": "💬", "label": "其他要求", "kind": "focus_input"},
            ]
        else:
            content = (
                f"Your budget is {format_money(confirmed_budget, cur)}, while this itinerary totals {format_money(grand_total, cur)} "
                f"(over budget by {format_money(over_by, cur)}).\n"
                f"Flights cost {format_money(flight_cost, cur)}. After estimated meals and contingency "
                f"({format_money(meals_cost + cont_cost, cur)}), only {format_money(remaining_for_lodging, cur)} remains for "
                f"{nights} night(s) of lodging and local transport (current hotel is {format_money(lodging_cost, cur)}).\n"
                "Which constraint would you like to relax so I can search again?\n"
                "I will keep your other travel preferences and confirmed LOCKED events."
            )
            options = [
                {"id": "lower_hotel_tier", "icon": "🏨", "label": "Lower hotel tier", "kind": "instant"},
                {"id": "accept_more_stops", "icon": "✈️", "label": "Accept more stops", "kind": "instant"},
                {"id": "adjust_dates", "icon": "📅", "label": "Adjust travel dates", "kind": "input_dates"},
                {"id": "shorten_trip", "icon": "🗓️", "label": "Shorten trip duration", "kind": "instant"},
                {
                    "id": "increase_budget",
                    "icon": "💰",
                    "label": f"Increase budget to {format_money(_dec(suggested_budget), cur)}",
                    "kind": "input_budget",
                    "suggested_value": suggested_budget,
                },
                {"id": "custom", "icon": "💬", "label": "Other requirements", "kind": "focus_input"},
            ]

        return "conflict", {
            "role": "assistant",
            "kind": "budget_conflict",
            "validation_status": status,
            "content": content,
            "breakdown": {
                "currency": cur,
                "confirmed_budget": format(confirmed_budget, "f"),
                "grand_total": format(grand_total, "f"),
                "over_by": format(over_by, "f"),
                "flight_cost": format(flight_cost, "f"),
                "lodging_cost": format(lodging_cost, "f"),
                "meals_and_contingency": format(meals_cost + cont_cost, "f"),
                "remaining_for_lodging": format(remaining_for_lodging, "f"),
                "nights": nights,
            },
            "options": options,
        }

    # 2) SCHEDULE / EVIDENCE CONFLICT
    if status != "Valid against evidence":
        reason_lines = "\n".join(f"• {r}" for r in reasons) if reasons else f"• Status: {status}"
        if lang == "zh":
            content = (
                f"当前方案校验结果为 **{status}**，检测到时间或证据冲突：\n{reason_lines}\n"
                "你希望我如何调整？（我会保留你的已确认固定日程）"
            )
            options = [
                {"id": "shift_start_earlier", "icon": "📅", "label": "提前一天出发", "kind": "instant"},
                {"id": "accept_more_stops", "icon": "✈️", "label": "放宽中转找更早航班", "kind": "instant"},
                {"id": "adjust_dates", "icon": "🗓️", "label": "调整出行日期", "kind": "input_dates"},
                {"id": "custom", "icon": "💬", "label": "其他修改要求", "kind": "focus_input"},
            ]
        else:
            content = (
                f"This candidate is **{status}** due to schedule or evidence issues:\n{reason_lines}\n"
                "How would you like to adjust? (Your confirmed LOCKED events will be preserved.)"
            )
            options = [
                {"id": "shift_start_earlier", "icon": "📅", "label": "Depart 1 day earlier", "kind": "instant"},
                {"id": "accept_more_stops", "icon": "✈️", "label": "Allow more stops for earlier arrival", "kind": "instant"},
                {"id": "adjust_dates", "icon": "🗓️", "label": "Adjust travel dates", "kind": "input_dates"},
                {"id": "custom", "icon": "💬", "label": "Other adjustments", "kind": "focus_input"},
            ]
        return "conflict", {
            "role": "assistant",
            "kind": "schedule_conflict",
            "validation_status": status,
            "content": content,
            "reasons": reasons,
            "options": options,
        }

    # 3) VALID AGAINST EVIDENCE — check soft preference warnings & ask satisfaction!
    photo_cnt = sum(1 for i in items if i.get("item_type") == "photo_spot")
    activity_cnt = sum(1 for i in items if i.get("item_type") == "activity")
    transit_cnt = sum(1 for i in items if i.get("item_type") == "transit")
    unmet_notes = [a for a in assumptions if a.lower().startswith("preference not met") or a.lower().startswith("partial preference")]

    total_txt = format_money(grand_total, cur) if grand_total is not None else "N/A"
    headroom_txt = format_money(headroom, cur) if headroom is not None else "N/A"

    if lang == "zh":
        summary_lines = [
            f"行程已生成并通过确定性校验（**{status}**）！",
            f"• 预计总费用：{total_txt}（剩余预算 {headroom_txt}）",
            f"• 每日安排：包含 {photo_cnt} 个摄影点、{activity_cnt} 项每日景点/活动、{transit_cnt} 段酒店出发通勤指引。",
        ]
        if unmet_notes:
            summary_lines.append("⚠️ 部分软偏好提示：\n" + "\n".join(f"  - {n}" for n in unmet_notes))
        summary_lines.append("你对这套行程满意吗？如果满意可以直接保存为最终行程，也可以告诉我哪里需要继续微调。")
        options = [
            {"id": "accept_plan", "icon": "✅", "label": "满意，保存最终行程", "kind": "accept"},
            {"id": "add_photo_spots", "icon": "📸", "label": "补充/调整摄影点与活动", "kind": "instant"},
            {"id": "lower_hotel_tier", "icon": "🏨", "label": "换更实惠的酒店", "kind": "instant"},
            {"id": "custom", "icon": "✏️", "label": "修改其他部分", "kind": "focus_input"},
        ]
    else:
        summary_lines = [
            f"Your itinerary is ready and **{status}**!",
            f"• Estimated total: {total_txt} (remaining budget {headroom_txt})",
            f"• Daily schedule: {photo_cnt} photo spot(s), {activity_cnt} daily visit(s), and {transit_cnt} hotel-origin transit leg(s).",
        ]
        if unmet_notes:
            summary_lines.append("Soft preference notices:\n" + "\n".join(f"  - {n}" for n in unmet_notes))
        summary_lines.append("Are you satisfied with this itinerary? You can save it as your final plan or request specific adjustments.")
        options = [
            {"id": "accept_plan", "icon": "✅", "label": "Accept & save final itinerary", "kind": "accept"},
            {"id": "add_photo_spots", "icon": "📸", "label": "Add / adjust photo spots", "kind": "instant"},
            {"id": "lower_hotel_tier", "icon": "🏨", "label": "Try a lower hotel tier", "kind": "instant"},
            {"id": "custom", "icon": "✏️", "label": "Modify something else", "kind": "focus_input"},
        ]

    return "review", {
        "role": "assistant",
        "kind": "review_itinerary",
        "validation_status": status,
        "content": "\n".join(summary_lines),
        "unmet_notes": unmet_notes,
        "options": options,
    }


__all__ = [
    "apply_quick_action",
    "build_missing_info_message",
    "build_ready_to_plan_message",
    "detect_language",
    "diagnose_version",
    "empty_draft",
    "format_money",
    "merge_draft_from_text",
    "missing_required_fields",
    "normalize_draft",
]
