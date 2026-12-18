"""确定性规划器（P1 负责，MVP 核心路径 + Phase 3 Fixed events 约束感知规划）。

无需 LLM 即可端到端运行：
- 结合 Fixed events（硬约束会议时间）、行程日期边界、预算与偏好，对候选 (航班, 酒店)
  做联合筛选与有界修复（<= 2 次），不再只挑最便宜航班而忽略固定日程。
- 调用 Calculation API 做预算、日程与证据新鲜度的权威校验。
- MOCK 模式下 100% 保持东京验收基线形状；LIVE 模式下生成包含去程航班、酒店入住/退房、
  固定会议、返程航班及透明估算假设的实用行程单。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.agent.state import (
    ConfirmedInput,
    DemoOptions,
    Draft,
    Fx,
    Lodging,
    Meta,
    Route,
    Source,
    Transport,
    VersionItem,
)
from app.calculation.schemas import (
    BudgetLine,
    CalculateBudgetRequest,
    CheckScheduleRequest,
    EvidenceFreshness,
    FxRate,
    LodgingStay,
    RouteEvidence,
    TimedItem,
    ValidateItineraryRequest,
)
from app.calculation.validator import validate_itinerary
from app.config import settings

# 显式预算估算项的 evidence_id（docs/09：列入 assumptions）
MEALS_EVIDENCE_ID = "MEALS"
CONTINGENCY_EVIDENCE_ID = "CONT"
# 市内交通金额沿用对应路线的证据 ID（H-07 为 R-09，H-09 为 R-08）
LOCAL_TRANSPORT_FALLBACK_EVIDENCE_ID = "R-09"
ASSUMPTIONS = ["Meals and contingency are estimates."]
ARRIVAL_ITEM_ID = "arrival"
ARRIVAL_LOCATION = "Airport"
SHORTER_COMMUTE_PREFERENCE = "shorter commute"
DEFAULT_BUFFER_MIN = 15

# LIVE 模式下按用户预算币种给出的透明每日餐饮 / 应急金估算基准（Decimal 字符串，非 float）。
_LIVE_DAILY_MEALS: dict[str, Decimal] = {
    "CNY": Decimal("200.00"),
    "USD": Decimal("30.00"),
    "EUR": Decimal("28.00"),
    "GBP": Decimal("25.00"),
    "JPY": Decimal("4500"),
    "HKD": Decimal("220.00"),
    "SGD": Decimal("40.00"),
}
_LIVE_DAILY_CONTINGENCY: dict[str, Decimal] = {
    "CNY": Decimal("100.00"),
    "USD": Decimal("15.00"),
    "EUR": Decimal("14.00"),
    "GBP": Decimal("12.00"),
    "JPY": Decimal("2200"),
    "HKD": Decimal("110.00"),
    "SGD": Decimal("20.00"),
}

_META_FIELDS = {"source_id", "observed_at", "expires_at", "mode"}


@dataclass
class PlanOutcome:
    draft: Draft
    repair_attempts: int
    model_calls: int = 0
    cost_usd: str = "0.00"
    selected_transport: Transport | None = None
    selected_lodging: Lodging | None = None


def _decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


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


def _event_title(event) -> str:
    """固定日程标题：用户常只填 "Meeting"，展示时补上地点。"""
    if not event.location or event.location.casefold() in event.title.casefold():
        return event.title
    return f"{event.title} at {event.location}"


def _is_live(transport: Transport, lodging: Lodging) -> bool:
    return transport.mode == "LIVE" or lodging.mode == "LIVE"


def _pref_has(preferences: list[str] | None, *keywords: str) -> bool:
    joined = " ".join(preferences or []).casefold()
    return any(kw in joined for kw in keywords)


class DeterministicPlanner:
    """确定性规划器：结合固定日程、预算与偏好把候选转换为经权威校验的草案。"""

    def plan(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        now: datetime | None = None,
        preferences: list[str] | None = None,
        model_consent: bool = False,
        preferred_transport_id: str | None = None,
        preferred_lodging_id: str | None = None,
        extra_assumptions: list[str] | None = None,
    ) -> PlanOutcome:
        prefs = confirmed.preferences if preferences is None else preferences
        arrival_route = self._arrival_route(options.routes, confirmed)

        ranked_transports = self._rank_transports(
            options.transport, confirmed, arrival_route, prefs, preferred_transport_id
        )
        ranked_lodgings = self._rank_lodgings(
            options.lodging, prefs, preferred_lodging_id
        )
        if not ranked_transports or not ranked_lodgings:
            raise ValueError("Not enough candidates to assemble an itinerary.")

        transport = ranked_transports[0]
        lodging = ranked_lodgings[0]
        repair_attempts = 0
        draft = self._assemble(
            confirmed, options, transport, lodging, now, extra_assumptions=extra_assumptions
        )

        # 有界修复循环（<= settings.max_repair_attempts）：
        # 根据失败原因有针对性地切换航班（日程/到达冲突）或酒店（预算/住宿问题）。
        tried_pairs = {(transport.source_id, lodging.source_id)}
        alt_transports = list(ranked_transports[1:])
        alt_lodgings = list(ranked_lodgings[1:])

        while (
            draft.validation.status != "Valid against evidence"
            and repair_attempts < settings.max_repair_attempts
        ):
            schedule_failed = (
                draft.validation.schedule is not None
                and draft.validation.schedule.status == "fail"
            )
            next_pair: tuple[Transport, Lodging] | None = None

            if schedule_failed and alt_transports:
                cand_t = alt_transports.pop(0)
                if (cand_t.source_id, lodging.source_id) not in tried_pairs:
                    next_pair = (cand_t, lodging)
            elif alt_lodgings:
                cand_l = alt_lodgings.pop(0)
                if (transport.source_id, cand_l.source_id) not in tried_pairs:
                    next_pair = (transport, cand_l)
            elif alt_transports:
                cand_t = alt_transports.pop(0)
                if (cand_t.source_id, lodging.source_id) not in tried_pairs:
                    next_pair = (cand_t, lodging)

            if next_pair is None:
                break

            transport, lodging = next_pair
            tried_pairs.add((transport.source_id, lodging.source_id))
            repair_attempts += 1
            draft = self._assemble(
                confirmed, options, transport, lodging, now, extra_assumptions=extra_assumptions
            )

        return PlanOutcome(
            draft=draft,
            repair_attempts=repair_attempts,
            selected_transport=transport,
            selected_lodging=lodging,
        )

    # ---- 约束感知候选排序 ----

    @staticmethod
    def _rank_transports(
        transports: list[Transport],
        confirmed: ConfirmedInput,
        arrival_route: Route | None,
        preferences: list[str] | None = None,
        preferred_id: str | None = None,
    ) -> list[Transport]:
        priced = [t for t in transports if _decimal(t.price) is not None]
        if not priced:
            return []

        try:
            trip_tz = ZoneInfo(confirmed.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            trip_tz = dt_timezone.utc
        start_d = date.fromisoformat(confirmed.start_date)
        end_d = date.fromisoformat(confirmed.end_date)

        first_event = min(confirmed.fixed_events, key=lambda fe: fe.start_utc, default=None)
        first_event_start = _parse_utc(first_event.start_utc) if first_event else None
        route_min = arrival_route.duration_min if arrival_route is not None else 0

        prefer_direct = _pref_has(preferences, "direct", "nonstop", "non-stop")
        prefer_morning = _pref_has(preferences, "morning", "early")

        def sort_key(t: Transport) -> tuple:
            arr = _parse_utc(t.arrive_utc)
            has_arrival = arr is not None
            in_bounds = False
            meets_meeting = True
            morning_score = 1
            if arr is not None:
                local_arr = arr.astimezone(trip_tz)
                in_bounds = start_d <= local_arr.date() <= end_d
                if first_event_start is not None:
                    required = arr + timedelta(minutes=route_min + DEFAULT_BUFFER_MIN)
                    meets_meeting = required <= first_event_start
                if prefer_morning:
                    morning_score = 0 if local_arr.hour < 12 else 1

            direct_score = 0 if (not prefer_direct or t.stops == 0) else 1
            preferred_score = 0 if (preferred_id and t.source_id == preferred_id) else 1
            price_val = _decimal(t.price) or Decimal("999999999")
            # 硬约束优先级：有到达时刻 -> 赶得上固定会议 -> 在起止日期内 -> LLM推荐 -> 偏好 -> 价格最低
            return (
                0 if has_arrival else 1,
                0 if meets_meeting else 1,
                0 if in_bounds else 1,
                preferred_score,
                direct_score,
                morning_score,
                price_val,
            )

        return sorted(priced, key=sort_key)

    @staticmethod
    def _rank_lodgings(
        lodgings: list[Lodging],
        preferences: list[str] | None = None,
        preferred_id: str | None = None,
    ) -> list[Lodging]:
        priced = [l for l in lodgings if _decimal(l.total) is not None]
        if not priced:
            return []
        prefer_cheapest = _pref_has(
            preferences, "lower hotel tier", "budget hotel", "cheaper hotel", "cheapest hotel"
        )
        shorter = not prefer_cheapest and any(
            SHORTER_COMMUTE_PREFERENCE.casefold() in p.casefold() for p in (preferences or [])
        )

        def sort_key(l: Lodging) -> tuple:
            pref_score = 0 if (preferred_id and l.source_id == preferred_id) else 1
            commute_score = (
                l.commute_to_office_min if l.commute_to_office_min is not None else 10**9
            )
            price_val = _decimal(l.total) or Decimal("999999999")
            if prefer_cheapest:
                return (price_val, commute_score, pref_score)
            if shorter:
                return (commute_score, pref_score, price_val)
            return (pref_score, price_val)

        return sorted(priced, key=sort_key)

    # ---- 组装 ----

    def _assemble(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        now: datetime | None,
        extra_assumptions: list[str] | None = None,
    ) -> Draft:
        live = _is_live(transport, lodging)
        commute = self._commute_route(options.routes, lodging.source_id)
        arrival = self._arrival_route(options.routes, confirmed)
        hop_routes = self._inter_event_routes(options.routes, confirmed)

        budget, budget_assumptions = self._build_budget(confirmed, options, transport, lodging, commute, live)
        schedule = self._build_schedule(confirmed, lodging, transport, arrival, hop_routes)
        evidence = self._build_evidence(
            confirmed, options, transport, lodging, commute, arrival, hop_routes, live
        )
        validation = validate_itinerary(
            ValidateItineraryRequest(budget=budget, schedule=schedule, evidence=evidence),
            now=now,
        )

        assumptions = self._build_assumptions(
            live, budget_assumptions, arrival, hop_routes, extra_assumptions,
            confirmed=confirmed, transport=transport,
        )
        validation = validation.model_copy(update={"assumptions": assumptions})

        items = self._build_items(confirmed, transport, lodging, arrival, live)
        sources = self._build_sources(
            confirmed, options, transport, lodging, commute, arrival, hop_routes, live
        )
        return Draft(items=items, validation=validation, evidence=sources)

    def _build_assumptions(
        self,
        live: bool,
        budget_assumptions: list[str],
        arrival: Route | None,
        hop_routes: list[tuple[str, str, Route]],
        extra_assumptions: list[str] | None,
        confirmed: ConfirmedInput | None = None,
        transport: Transport | None = None,
    ) -> list[str]:
        if not live:
            return list(ASSUMPTIONS)
        out = list(budget_assumptions)
        if confirmed is not None and transport is not None and transport.arrive_utc:
            arr_dt = _parse_utc(transport.arrive_utc)
            if arr_dt is not None:
                try:
                    tz = ZoneInfo(confirmed.timezone)
                except (ZoneInfoNotFoundError, ValueError):
                    tz = dt_timezone.utc
                arr_local = arr_dt.astimezone(tz)
                start_d = date.fromisoformat(confirmed.start_date)
                if arr_local.date() > start_d:
                    out.append(
                        f"Outbound flight arrives on {arr_local.strftime('%d %b %Y')}; "
                        "hotel check-in is adjusted to after arrival (first night held for late arrival)."
                    )
        if arrival is not None and arrival.raw.get("estimated"):
            method = arrival.raw.get("method")
            if method == "osrm_estimate":
                out.append(
                    f"Airport-to-venue transfer ({arrival.duration_min} min) is estimated via OSM/OSRM road routing plus airport exit time."
                )
            else:
                out.append(
                    f"Airport-to-venue transfer ({arrival.duration_min} min) uses the destination city airport transfer baseline."
                )
        for _, _, r in hop_routes:
            if r.raw.get("estimated"):
                out.append(
                    f"Transfer from {r.from_} to {r.to} ({r.duration_min} min) is estimated."
                )
        for note in extra_assumptions or []:
            if note and note not in out:
                out.append(note)
        return out

    def _build_budget(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        commute: Route | None,
        live: bool,
    ) -> tuple[CalculateBudgetRequest, list[str]]:
        bd = options.budget_defaults
        lines = [
            BudgetLine(
                item_id="t", category="transport", quantity=1,
                unit_price=transport.price, currency=transport.currency,
                evidence_id=transport.source_id,
            ),
            BudgetLine(
                item_id="h", category="lodging", quantity=1,
                unit_price=lodging.total, currency=lodging.currency,
                evidence_id=lodging.source_id,
            ),
        ]
        if lodging.local_transport_total is not None:
            local_evidence_id = commute.source_id if commute else LOCAL_TRANSPORT_FALLBACK_EVIDENCE_ID
            lines.append(
                BudgetLine(
                    item_id="l", category="local", quantity=1,
                    unit_price=lodging.local_transport_total, currency=lodging.currency,
                    evidence_id=local_evidence_id,
                )
            )

        assumptions: list[str] = list(ASSUMPTIONS)
        if live:
            days = (
                date.fromisoformat(confirmed.end_date) - date.fromisoformat(confirmed.start_date)
            ).days + 1
            cur = confirmed.currency.upper()
            meal_unit = _LIVE_DAILY_MEALS.get(cur, Decimal("30.00"))
            cont_unit = _LIVE_DAILY_CONTINGENCY.get(cur, Decimal("15.00"))
            meals_amt = str((meal_unit * days).quantize(meal_unit, rounding=ROUND_HALF_UP))
            cont_amt = str((cont_unit * days).quantize(cont_unit, rounding=ROUND_HALF_UP))
            lines.extend([
                BudgetLine(
                    item_id="m", category="meals", quantity=1,
                    unit_price=meals_amt, currency=cur, evidence_id=MEALS_EVIDENCE_ID,
                ),
                BudgetLine(
                    item_id="c", category="contingency", quantity=1,
                    unit_price=cont_amt, currency=cur, evidence_id=CONTINGENCY_EVIDENCE_ID,
                ),
            ])
            assumptions = [
                f"Meals ({cur} {meal_unit}/day × {days} days) and contingency ({cur} {cont_unit}/day × {days} days) are estimates."
            ]
        else:
            lines.extend([
                BudgetLine(
                    item_id="m", category="meals", quantity=1,
                    unit_price=bd.meals["amount"], currency=bd.meals["currency"],
                    evidence_id=MEALS_EVIDENCE_ID,
                ),
                BudgetLine(
                    item_id="c", category="contingency", quantity=1,
                    unit_price=bd.contingency["amount"], currency=bd.contingency["currency"],
                    evidence_id=CONTINGENCY_EVIDENCE_ID,
                ),
            ])

        return (
            CalculateBudgetRequest(
                base_currency=confirmed.currency,
                confirmed_budget=confirmed.budget_amount,
                lines=lines,
                fx_rates=self._build_fx_rates(confirmed.currency, options.fx_rates),
            ),
            assumptions,
        )

    @staticmethod
    def _build_fx_rates(base_currency: str, fx_rates: list[Fx]) -> dict[str, FxRate]:
        result: dict[str, FxRate] = {}
        for fx in fx_rates:
            if fx.to != base_currency:
                continue
            evidence_id = "FX-BASE" if fx.from_ == fx.to else fx.source_id
            result[fx.from_] = FxRate(
                rate=fx.rate, evidence_id=evidence_id, observed_at=fx.observed_at
            )
        return result

    def _build_schedule(
        self,
        confirmed: ConfirmedInput,
        lodging: Lodging,
        transport: Transport,
        arrival: Route | None,
        hop_routes: list[tuple[str, str, Route]],
    ) -> CheckScheduleRequest:
        items: list[TimedItem] = []
        if transport.arrive_utc is not None:
            items.append(
                TimedItem(
                    item_id=ARRIVAL_ITEM_ID,
                    start_utc=transport.arrive_utc,
                    end_utc=transport.arrive_utc,
                    tz=confirmed.timezone,
                    location=ARRIVAL_LOCATION,
                    locked=False,
                )
            )
        items.extend(
            TimedItem(
                item_id=fe.id,
                start_utc=fe.start_utc,
                end_utc=fe.end_utc,
                tz=fe.tz,
                location=fe.location,
                locked=fe.locked,
            )
            for fe in confirmed.fixed_events
        )

        routes: list[RouteEvidence] = []
        if arrival is not None and transport.arrive_utc is not None and confirmed.fixed_events:
            first_event = min(confirmed.fixed_events, key=lambda fe: fe.start_utc)
            routes.append(
                RouteEvidence(
                    from_item_id=ARRIVAL_ITEM_ID,
                    to_item_id=first_event.id,
                    duration_min=arrival.duration_min,
                    evidence_id=arrival.source_id,
                )
            )
        for prev_id, next_id, hop in hop_routes:
            routes.append(
                RouteEvidence(
                    from_item_id=prev_id,
                    to_item_id=next_id,
                    duration_min=hop.duration_min,
                    evidence_id=hop.source_id,
                )
            )

        # A single hotel is quoted from the start date. Compare its actual nights
        # with the full stay instead of allocating one synthetic record per night.
        schedule = CheckScheduleRequest(
            start_date=confirmed.start_date,
            end_date=confirmed.end_date,
            timezone=confirmed.timezone,
            items=items,
            routes=routes,
            buffer_min=DEFAULT_BUFFER_MIN,
            consecutive_lodging_nights=lodging.nights,
        )
        # Preserve the published per-night records and input hashes of the
        # fixed demo fixture. Its quoted nights, not the request, bound the list.
        start = date.fromisoformat(confirmed.start_date)
        nights = (date.fromisoformat(confirmed.end_date) - start).days
        if lodging.mode == "MOCK" and nights == lodging.nights:
            schedule.consecutive_lodging_nights = None
            schedule.required_overnight_dates = [
                (start + timedelta(days=i)).isoformat() for i in range(nights)
            ]
            schedule.lodging_stays = [
                LodgingStay(stay_id=f"{lodging.source_id}@{d}", date=d, evidence_id=lodging.source_id)
                for d in schedule.required_overnight_dates
            ]
        return schedule

    def _used_fx_entries(
        self, confirmed: ConfirmedInput, options: DemoOptions, transport: Transport, lodging: Lodging, live: bool
    ) -> list[Fx]:
        base = confirmed.currency
        needed_currencies = {base}
        if live:
            needed_currencies.add(transport.currency)
            needed_currencies.add(lodging.currency)
        entries: list[Fx] = []
        seen: set[str] = set()
        for fx in options.fx_rates:
            if fx.to == base and fx.from_ in needed_currencies:
                eid = "FX-BASE" if fx.from_ == fx.to else fx.source_id
                if eid not in seen:
                    seen.add(eid)
                    entries.append(fx)
        return entries

    def _build_evidence(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        commute: Route | None,
        arrival: Route | None,
        hop_routes: list[tuple[str, str, Route]],
        live: bool,
    ) -> list[EvidenceFreshness]:
        evidence = [
            EvidenceFreshness(evidence_id=transport.source_id, category="transport", observed_at=transport.observed_at),
            EvidenceFreshness(evidence_id=lodging.source_id, category="lodging", observed_at=lodging.observed_at),
        ]
        if commute is not None:
            evidence.append(EvidenceFreshness(evidence_id=commute.source_id, category="route", observed_at=commute.observed_at))
        if arrival is not None:
            evidence.append(EvidenceFreshness(evidence_id=arrival.source_id, category="route", observed_at=arrival.observed_at))
        for _, _, hop in hop_routes:
            evidence.append(EvidenceFreshness(evidence_id=hop.source_id, category="route", observed_at=hop.observed_at))
        for fx in self._used_fx_entries(confirmed, options, transport, lodging, live):
            eid = "FX-BASE" if fx.from_ == fx.to else fx.source_id
            evidence.append(EvidenceFreshness(evidence_id=eid, category="fx", observed_at=fx.observed_at))
        return evidence

    @staticmethod
    def _commute_route(routes: list[Route], lodging_source_id: str) -> Route | None:
        for r in routes:
            if r.from_ == lodging_source_id and "office" in r.to.lower():
                return r
        return None

    @staticmethod
    def _arrival_route(routes: list[Route], confirmed: ConfirmedInput) -> Route | None:
        first_event = min(confirmed.fixed_events, key=lambda fe: fe.start_utc, default=None)
        office = first_event.location if first_event is not None else None
        for r in routes:
            if r.from_.casefold() != ARRIVAL_LOCATION.casefold():
                continue
            if office is not None and r.to.casefold() == office.casefold():
                return r
        for r in routes:
            if r.from_.casefold() == ARRIVAL_LOCATION.casefold() and "office" in r.to.casefold():
                return r
        # LIVE 估算路线（Airport -> 目标地点 / 市中心）
        for r in routes:
            if r.from_.casefold() == ARRIVAL_LOCATION.casefold() and r.mode == "LIVE":
                return r
        return None

    @staticmethod
    def _inter_event_routes(routes: list[Route], confirmed: ConfirmedInput) -> list[tuple[str, str, Route]]:
        if len(confirmed.fixed_events) < 2:
            return []
        ordered = sorted(confirmed.fixed_events, key=lambda fe: fe.start_utc)
        by_id = {r.source_id: r for r in routes}
        result: list[tuple[str, str, Route]] = []
        for idx, (prev_ev, next_ev) in enumerate(zip(ordered, ordered[1:]), start=1):
            hop = by_id.get(f"R-EST-HOP-{idx}")
            if hop is not None:
                result.append((prev_ev.id, next_ev.id, hop))
        return result

    def _build_items(
        self,
        confirmed: ConfirmedInput,
        transport: Transport,
        lodging: Lodging,
        arrival: Route | None,
        live: bool,
    ) -> list[VersionItem]:
        if not live:
            items: list[VersionItem] = []
            if transport.arrive_utc is not None:
                evidence_ids = [transport.source_id]
                if arrival is not None:
                    evidence_ids.append(arrival.source_id)
                items.append(
                    VersionItem(
                        item_id=ARRIVAL_ITEM_ID,
                        title=f"Arrival in {confirmed.destination}",
                        start_utc=transport.arrive_utc,
                        end_utc=transport.arrive_utc,
                        tz=confirmed.timezone,
                        locked=False,
                        evidence_ids=evidence_ids,
                    )
                )
            items.extend(
                VersionItem(
                    item_id=fe.id,
                    title=_event_title(fe),
                    start_utc=fe.start_utc,
                    end_utc=fe.end_utc,
                    tz=fe.tz,
                    locked=fe.locked,
                    evidence_ids=[],
                )
                for fe in confirmed.fixed_events
            )
            return sorted(items, key=lambda item: item.start_utc)

        # ---- LIVE 模式：构造完整实用的行程单时间线 ----
        items = []
        try:
            trip_tz = ZoneInfo(confirmed.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            trip_tz = dt_timezone.utc

        # 1) 去程航班
        if transport.arrive_utc is not None:
            evidence_ids = [transport.source_id]
            if arrival is not None:
                evidence_ids.append(arrival.source_id)
            parts: list[str] = []
            if transport.airline:
                parts.append(transport.airline)
            if transport.flight_number:
                parts.append(transport.flight_number)
            label = " ".join(parts) or "Outbound flight"
            route_txt = (
                f"{transport.depart_airport} → {transport.arrive_airport}"
                if transport.depart_airport and transport.arrive_airport
                else f"to {confirmed.destination}"
            )
            stops_txt = (
                "Direct"
                if transport.stops == 0
                else (f"{transport.stops} stop" if transport.stops == 1 else f"{transport.stops} stops")
                if transport.stops is not None
                else ""
            )
            details = ", ".join(p for p in (route_txt, stops_txt) if p)

            arr_dt = _parse_utc(transport.arrive_utc)
            dep_dt = _parse_utc(transport.depart_utc)
            start_iso = transport.arrive_utc
            # 若起飞与到达在目的地时区同一天且都在起止日期内，用完整起降时段展示
            if dep_dt and arr_dt and dep_dt <= arr_dt:
                local_dep_d = dep_dt.astimezone(trip_tz).date()
                local_arr_d = arr_dt.astimezone(trip_tz).date()
                if local_dep_d == local_arr_d and local_dep_d >= date.fromisoformat(confirmed.start_date):
                    start_iso = transport.depart_utc

            items.append(
                VersionItem(
                    item_id=ARRIVAL_ITEM_ID,
                    title=f"Flight: {label} ({details})",
                    start_utc=start_iso,
                    end_utc=transport.arrive_utc,
                    tz=confirmed.timezone,
                    locked=False,
                    evidence_ids=evidence_ids,
                    item_type="flight",
                    location=transport.arrive_airport or confirmed.destination,
                    source_badge="LIVE",
                )
            )

        # 2) 酒店入住（修复跨天航班导致入住早于航班降落的缺陷）
        start_d = date.fromisoformat(confirmed.start_date)
        end_d = date.fromisoformat(confirmed.end_date)
        default_checkin = datetime(start_d.year, start_d.month, start_d.day, 15, 0, tzinfo=trip_tz).astimezone(dt_timezone.utc)
        default_checkout = datetime(end_d.year, end_d.month, end_d.day, 10, 0, tzinfo=trip_tz).astimezone(dt_timezone.utc)
        ret_dep_dt = _parse_utc(transport.return_depart_utc)
        checkout_dt = default_checkout
        if end_d > start_d and ret_dep_dt is not None:
            if ret_dep_dt.astimezone(trip_tz).date() == end_d:
                early_checkout = ret_dep_dt - timedelta(hours=3)
                day_floor = datetime(end_d.year, end_d.month, end_d.day, 0, 0, tzinfo=trip_tz).astimezone(dt_timezone.utc)
                if early_checkout < checkout_dt:
                    checkout_dt = max(day_floor, early_checkout)

        arr_dt = _parse_utc(transport.arrive_utc)
        checkin_dt = default_checkin
        if arr_dt is not None:
            after_arrival = arr_dt + timedelta(minutes=60)
            if after_arrival > default_checkin:
                checkin_dt = after_arrival
            if end_d > start_d and checkin_dt >= checkout_dt:
                checkin_dt = max(arr_dt, checkout_dt - timedelta(minutes=30))
        hotel_name = lodging.name or f"Hotel {lodging.source_id}"
        room_bits = [b for b in (lodging.room_type, f"{lodging.nights} night{'s' if lodging.nights != 1 else ''}") if b]
        items.append(
            VersionItem(
                item_id="hotel_checkin",
                title=f"Hotel check-in: {hotel_name} ({', '.join(room_bits)})",
                start_utc=_format_utc(checkin_dt),
                end_utc=_format_utc(checkin_dt),
                tz=confirmed.timezone,
                locked=False,
                evidence_ids=[lodging.source_id],
                item_type="lodging",
                location=hotel_name,
                source_badge="LIVE",
            )
        )

        # 3) 固定日程（LOCKED）
        items.extend(
            VersionItem(
                item_id=fe.id,
                title=_event_title(fe),
                start_utc=fe.start_utc,
                end_utc=fe.end_utc,
                tz=fe.tz,
                locked=fe.locked,
                evidence_ids=[],
                item_type="fixed_event",
                location=fe.location,
                source_badge="USER",
            )
            for fe in confirmed.fixed_events
        )

        # 4) 酒店退房（多日行程）
        if end_d > start_d:
            items.append(
                VersionItem(
                    item_id="hotel_checkout",
                    title=f"Hotel check-out: {hotel_name}",
                    start_utc=_format_utc(checkout_dt),
                    end_utc=_format_utc(checkout_dt),
                    tz=confirmed.timezone,
                    locked=False,
                    evidence_ids=[lodging.source_id],
                    item_type="lodging",
                    location=hotel_name,
                    source_badge="LIVE",
                )
            )

        # 5) 返程航班（若有往返票）
        if transport.return_depart_utc is not None:
            ret_label = transport.return_flight_number or transport.airline or "Return flight"
            ret_route = (
                f"{transport.return_depart_airport} → {transport.return_arrive_airport}"
                if transport.return_depart_airport and transport.return_arrive_airport
                else f"to {confirmed.origin}"
            )
            ret_stops = (
                "Direct"
                if transport.return_stops == 0
                else (f"{transport.return_stops} stop" if transport.return_stops == 1 else f"{transport.return_stops} stops")
                if transport.return_stops is not None
                else ""
            )
            ret_details = ", ".join(p for p in (ret_route, ret_stops) if p)
            ret_end = transport.return_arrive_utc or transport.return_depart_utc
            # 若返程跨天，仅以起飞点展示，避免显示混淆
            ret_arr_dt = _parse_utc(ret_end)
            if ret_dep_dt and ret_arr_dt and ret_dep_dt.astimezone(trip_tz).date() != ret_arr_dt.astimezone(trip_tz).date():
                ret_end = transport.return_depart_utc
            items.append(
                VersionItem(
                    item_id="return_flight",
                    title=f"Return flight: {ret_label} ({ret_details})",
                    start_utc=transport.return_depart_utc,
                    end_utc=ret_end,
                    tz=confirmed.timezone,
                    locked=False,
                    evidence_ids=[transport.source_id],
                    item_type="flight",
                    location=transport.return_depart_airport or confirmed.destination,
                    source_badge="LIVE",
                )
            )

        return sorted(items, key=lambda item: item.start_utc)

    def _build_sources(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        commute: Route | None,
        arrival: Route | None,
        hop_routes: list[tuple[str, str, Route]],
        live: bool,
    ) -> list[Source]:
        sources = [
            self._source(transport, "transport"),
            self._source(lodging, "lodging"),
        ]
        if commute is not None:
            sources.append(self._source(commute, "route"))
        if arrival is not None:
            sources.append(self._source(arrival, "route"))
        for _, _, hop in hop_routes:
            sources.append(self._source(hop, "route"))
        for fx in self._used_fx_entries(confirmed, options, transport, lodging, live):
            sources.append(self._source(fx, "fx"))
        return sources

    @staticmethod
    def _source(candidate: Meta, category: str) -> Source:
        if candidate.raw:
            payload = dict(candidate.raw)
        else:
            payload = {
                k: v
                for k, v in candidate.model_dump(mode="json").items()
                if k not in _META_FIELDS and v is not None
            }
        return Source(
            source_id=candidate.source_id,
            observed_at=candidate.observed_at,
            expires_at=candidate.expires_at,
            mode=candidate.mode,
            category=category,
            payload=payload,
        )
