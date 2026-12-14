"""确定性演示规划器（P1 负责，MVP 核心路径）。

无需 LLM：按固定规则从 DemoOptions 中选择候选，组装预算行、日程条目与住宿记录，
调用 Calculation API 校验；必要时在限额内修复（最多 2 次）。是"确定性演示降级路径"
（CLAUDE.md 第 1 节）的实现。

候选选择规则（确定性）：
  - 交通：取价格最低且有抵达时刻的候选（东京 demo 为 T-12，1800.00）
  - 住宿：取两晚合计最低的候选（东京 demo 为 H-07，1800.00）
费用映射见 docs/09「东京数据从夹具到计算的映射」。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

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
# UC-07 确定性重规划唯一支持的用户偏好变更：优先最短通勤（东京 demo 由 H-07 换到 H-09）。
SHORTER_COMMUTE_PREFERENCE = "shorter commute"

_META_FIELDS = {"source_id", "observed_at", "expires_at", "mode"}


@dataclass
class PlanOutcome:
    draft: Draft
    repair_attempts: int
    model_calls: int = 0
    cost_usd: str = "0.00"


def _decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _event_title(event) -> str:
    """固定日程标题：用户常只填 "Meeting"，展示时补上地点。"""
    if not event.location or event.location.casefold() in event.title.casefold():
        return event.title
    return f"{event.title} at {event.location}"


class DeterministicPlanner:
    """确定性规划器：把候选转换为可校验的预算/日程，产出候选草案。"""

    def plan(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        now: datetime | None = None,
        preferences: list[str] | None = None,
        model_consent: bool = False,
    ) -> PlanOutcome:
        # model_consent 仅供 LlmPlanner 使用；确定性规划器忽略它（统一接口）。
        prefs = confirmed.preferences if preferences is None else preferences
        transport = self._pick_transport(options.transport)
        lodging = self._pick_lodging(options.lodging, prefs)
        if transport is None or lodging is None:
            raise ValueError("Not enough candidates to assemble an itinerary.")

        repair_attempts = 0
        draft = self._assemble(confirmed, options, transport, lodging, now)

        # 修复循环（≤2 次）：换住宿候选
        fallback_lodgings = [l for l in options.lodging if l.source_id != lodging.source_id]
        while (
            draft.validation.status != "Valid against evidence"
            and repair_attempts < settings.max_repair_attempts
            and fallback_lodgings
        ):
            lodging = fallback_lodgings.pop(0)
            repair_attempts += 1
            draft = self._assemble(confirmed, options, transport, lodging, now)

        return PlanOutcome(draft=draft, repair_attempts=repair_attempts)

    # ---- 候选选择 ----

    @staticmethod
    def _pick_transport(transports: list[Transport]) -> Transport | None:
        priced = [t for t in transports if _decimal(t.price) is not None]
        if not priced:
            return None
        with_arrival = [t for t in priced if t.arrive_utc is not None]
        return min(with_arrival or priced, key=lambda t: _decimal(t.price))

    @staticmethod
    def _pick_lodging(lodgings: list[Lodging], preferences: list[str] | None = None) -> Lodging | None:
        priced = [l for l in lodgings if _decimal(l.total) is not None]
        if not priced:
            return None
        # UC-07：用户偏好“最短通勤”时改用最近酒店（东京 demo：H-09 通勤 20 分钟）。
        # LIVE 酒店无通勤数据（None）时退化为不排序，避免比较 None 崩溃。
        if any(SHORTER_COMMUTE_PREFERENCE.casefold() in p.casefold() for p in (preferences or [])):
            return min(
                priced,
                key=lambda l: l.commute_to_office_min
                if l.commute_to_office_min is not None
                else 10**9,
            )
        return min(priced, key=lambda l: _decimal(l.total))

    # ---- 组装 ----

    def _assemble(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        now: datetime | None,
    ) -> Draft:
        commute = self._commute_route(options.routes, lodging.source_id)
        arrival = self._arrival_route(options.routes, confirmed)
        budget = self._build_budget(confirmed, options, transport, lodging, commute)
        schedule = self._build_schedule(confirmed, lodging, transport, arrival)
        evidence = self._build_evidence(confirmed, options, transport, lodging, commute, arrival)
        validation = validate_itinerary(
            ValidateItineraryRequest(budget=budget, schedule=schedule, evidence=evidence),
            now=now,
        )
        # 餐饮与应急金是显式估算（BR-01 / docs/09），在报告 assumptions 中说明。
        validation = validation.model_copy(update={"assumptions": list(ASSUMPTIONS)})
        items = self._build_items(confirmed, transport, arrival)
        sources = self._build_sources(confirmed, options, transport, lodging, commute, arrival)
        return Draft(items=items, validation=validation, evidence=sources)

    def _build_budget(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        commute: Route | None,
    ) -> CalculateBudgetRequest:
        bd = options.budget_defaults
        lines = [
            BudgetLine(item_id="t", category="transport", quantity=1, unit_price=transport.price, currency=transport.currency, evidence_id=transport.source_id),
            BudgetLine(item_id="h", category="lodging", quantity=1, unit_price=lodging.total, currency=lodging.currency, evidence_id=lodging.source_id),
        ]
        # LIVE 酒店无市内交通派生数据时，跳过该行（不虚构金额）。
        if lodging.local_transport_total is not None:
            local_evidence_id = commute.source_id if commute else LOCAL_TRANSPORT_FALLBACK_EVIDENCE_ID
            lines.append(
                BudgetLine(item_id="l", category="local", quantity=1, unit_price=lodging.local_transport_total, currency=lodging.currency, evidence_id=local_evidence_id)
            )
        lines.extend(
            [
                BudgetLine(item_id="m", category="meals", quantity=1, unit_price=bd.meals["amount"], currency=bd.meals["currency"], evidence_id=MEALS_EVIDENCE_ID),
                BudgetLine(item_id="c", category="contingency", quantity=1, unit_price=bd.contingency["amount"], currency=bd.contingency["currency"], evidence_id=CONTINGENCY_EVIDENCE_ID),
            ]
        )
        return CalculateBudgetRequest(
            base_currency=confirmed.currency,
            confirmed_budget=confirmed.budget_amount,
            lines=lines,
            fx_rates=self._build_fx_rates(confirmed.currency, options.fx_rates),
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

        overnight_dates = self._overnight_dates(confirmed.start_date, confirmed.end_date)
        stays = [
            LodgingStay(stay_id=f"{lodging.source_id}@{d}", date=d, evidence_id=lodging.source_id)
            for d in overnight_dates
        ]
        return CheckScheduleRequest(
            start_date=confirmed.start_date,
            end_date=confirmed.end_date,
            timezone=confirmed.timezone,
            items=items,
            routes=routes,
            buffer_min=15,
            required_overnight_dates=overnight_dates,
            lodging_stays=stays,
        )

    @staticmethod
    def _overnight_dates(start_date: str, end_date: str) -> list[str]:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        out: list[str] = []
        d = start
        while d < end:
            out.append(d.isoformat())
            d += timedelta(days=1)
        return out

    def _build_evidence(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        commute: Route | None,
        arrival: Route | None,
    ) -> list[EvidenceFreshness]:
        evidence = [
            EvidenceFreshness(evidence_id=transport.source_id, category="transport", observed_at=transport.observed_at),
            EvidenceFreshness(evidence_id=lodging.source_id, category="lodging", observed_at=lodging.observed_at),
        ]
        if commute is not None:
            evidence.append(EvidenceFreshness(evidence_id=commute.source_id, category="route", observed_at=commute.observed_at))
        if arrival is not None:
            evidence.append(EvidenceFreshness(evidence_id=arrival.source_id, category="route", observed_at=arrival.observed_at))
        base_fx = self._base_fx(confirmed.currency, options.fx_rates)
        if base_fx is not None:
            evidence.append(EvidenceFreshness(evidence_id="FX-BASE", category="fx", observed_at=base_fx.observed_at))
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
        # 优先精确匹配会议地点；用户常只填城市名（如 "Tokyo"），退化为“机场→办公地点”路线。
        for r in routes:
            if r.from_.casefold() != ARRIVAL_LOCATION.casefold():
                continue
            if office is not None and r.to.casefold() == office.casefold():
                return r
        for r in routes:
            if r.from_.casefold() == ARRIVAL_LOCATION.casefold() and "office" in r.to.casefold():
                return r
        return None

    @staticmethod
    def _base_fx(base_currency: str, fx_rates: list[Fx]) -> Fx | None:
        for fx in fx_rates:
            if fx.from_ == fx.to == base_currency:
                return fx
        return None

    def _build_items(
        self,
        confirmed: ConfirmedInput,
        transport: Transport,
        arrival: Route | None,
    ) -> list[VersionItem]:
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

    def _build_sources(
        self,
        confirmed: ConfirmedInput,
        options: DemoOptions,
        transport: Transport,
        lodging: Lodging,
        commute: Route | None,
        arrival: Route | None,
    ) -> list[Source]:
        sources = [
            self._source(transport, "transport"),
            self._source(lodging, "lodging"),
        ]
        if commute is not None:
            sources.append(self._source(commute, "route"))
        if arrival is not None:
            sources.append(self._source(arrival, "route"))
        base_fx = self._base_fx(confirmed.currency, options.fx_rates)
        if base_fx is not None:
            sources.append(self._source(base_fx, "fx"))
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
