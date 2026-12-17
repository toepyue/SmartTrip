"""交通与住宿适配器（P1 唐独彪 负责）。

提供 ``load_demo_options``：从东京夹具（或 ``SMARTTRIP_DEMO_CASE`` 指定的
共享样例场景）检索航班、酒店、路线与汇率，每类最多 3 个带 ``MOCK`` 标签的
合规选项，并附上受控时钟计算的证据有效期。

``GET /api/v1/trips/{id}/options``、规划器与 ``GET /options`` 都使用本入口，
保证三者看到同一份候选。
"""
from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfo
import logging

from app.adapters.base import (
    AdapterBase,
    AdapterError,
    demo_case,
    demo_clock,
    envelope,
    example_options,
    live_ready,
    load_fixture,
    parse_utc,
)
from app.adapters.live.destination_codes import resolve_destination_code
from app.adapters.live.fx_live_adapter import LiveFxAdapter
from app.adapters.live.hotelbeds_adapter import HotelbedsAdapter
from app.adapters.live.ignav_adapter import IgnavAdapter
from app.adapters.live.route_live_adapter import LiveRouteAdapter
from app.agent.state import BudgetDefaults, DemoOptions, Fx, Lodging, Route, Transport
from app.config import settings

logger = logging.getLogger(__name__)

MAX_PER_CATEGORY = 3
_META_KEYS = {"observed_at", "expires_at", "mode"}


def _payload(entry: dict) -> dict:
    """夹具原始字段（去掉证据元数据），用于版本证据的 ``payload``。"""
    return {key: value for key, value in entry.items() if key not in _META_KEYS}


def _build(model, entry: dict, category: str, clock, source_id: str | None = None, raw: dict | None = None):
    data = {key: value for key, value in entry.items() if key not in _META_KEYS}
    data.update(envelope(source_id or entry["source_id"], category, clock))
    data["raw"] = _payload(raw if raw is not None else entry)
    return model.model_validate(data)


def _prioritized_routes(routes: list[dict]) -> list[dict]:
    """把通往办公地点的路线排在前面，保证 3 项上限内规划器仍能取到所需路线。"""
    return sorted(routes, key=lambda route: "office" not in route.get("to", "").casefold())


def _fixture_fx(rates: list[dict], clock) -> list[Fx]:
    result: list[Fx] = []
    for entry in rates:
        # 基础币种对（CNY→CNY）在报告与版本证据中统一命名为 FX-BASE，
        # 原始 source_id（FX-01）保留在 payload。
        source_id = "FX-BASE" if entry["from"] == entry["to"] else entry["source_id"]
        result.append(_build(Fx, entry, "fx", clock, source_id=source_id, raw=entry))
    return result


def _options_from_fixture(clock) -> DemoOptions:
    fixture = load_fixture()
    return DemoOptions(
        transport=[
            _build(Transport, entry, "transport", clock)
            for entry in fixture["transport"]
        ],
        lodging=[
            _build(Lodging, entry, "lodging", clock)
            for entry in fixture["lodging"][:MAX_PER_CATEGORY]
        ],
        routes=[
            _build(Route, entry, "route", clock)
            for entry in _prioritized_routes(fixture["routes"])[:MAX_PER_CATEGORY]
        ],
        fx_rates=_fixture_fx(fixture["fx_rates"], clock),
        budget_defaults=BudgetDefaults.model_validate(fixture["budget_defaults"]),
    )


def _merge(raw: dict, entry: dict) -> dict:
    return {**raw, **{key: value for key, value in entry.items() if key not in _META_KEYS}}


def _options_from_case(case: str) -> DemoOptions:
    options, clock = example_options(case)
    fixture = load_fixture()
    transport_raw = {entry["source_id"]: entry for entry in fixture["transport"]}
    lodging_raw = {entry["source_id"]: entry for entry in fixture["lodging"]}
    route_raw = {entry["source_id"]: entry for entry in fixture["routes"]}
    fx_raw = {(entry["from"], entry["to"]): entry for entry in fixture["fx_rates"]}

    def selected(raw_index: dict, entries: list[dict]) -> list[dict]:
        return [_merge(raw_index[entry["source_id"]], entry) for entry in entries]

    fx_rates: list[Fx] = []
    for entry in options.get("fx_rates", []):
        raw = fx_raw[(entry["from"], entry["to"])]
        fx_rates.append(
            _build(Fx, _merge(raw, entry), "fx", clock, source_id=entry["source_id"], raw=raw)
        )

    return DemoOptions(
        transport=[
            _build(Transport, entry, "transport", clock)
            for entry in selected(transport_raw, options.get("transport", []))
        ],
        lodging=[
            _build(Lodging, entry, "lodging", clock)
            for entry in selected(lodging_raw, options.get("lodging", []))
        ],
        routes=[
            _build(Route, entry, "route", clock)
            for entry in selected(route_raw, options.get("routes", []))
        ],
        fx_rates=fx_rates,
        budget_defaults=BudgetDefaults.model_validate(
            options.get("budget_defaults") or fixture["budget_defaults"]
        ),
    )


def _live_ready() -> bool:
    """LIVE 是否可启用：开关打开且供应商凭据齐全（缺一即回退 MOCK）。"""
    return live_ready()


def _estimate_live_routes(destination: str, fixed_events: list | None) -> list[Route]:
    """Estimate Airport -> first event and inter-event routes via OSM/OSRM (fallback: city baseline)."""
    if not fixed_events:
        return []
    ordered = sorted(
        fixed_events,
        key=lambda fe: fe.start_utc if hasattr(fe, "start_utc") else fe["start_utc"],
    )
    route_adapter = LiveRouteAdapter()
    routes: list[Route] = []
    try:
        first_loc = ordered[0].location if hasattr(ordered[0], "location") else ordered[0].get("location")
        routes.append(
            route_adapter.estimate_airport_to_location(
                destination, first_loc, source_id="R-EST-AIRPORT"
            )
        )
        for idx, (prev_ev, next_ev) in enumerate(zip(ordered, ordered[1:]), start=1):
            loc_a = prev_ev.location if hasattr(prev_ev, "location") else prev_ev.get("location")
            loc_b = next_ev.location if hasattr(next_ev, "location") else next_ev.get("location")
            routes.append(
                route_adapter.estimate_point_to_point(
                    destination, loc_a, loc_b, source_id=f"R-EST-HOP-{idx}"
                )
            )
    finally:
        route_adapter.close()
    return routes


def _load_live_options(
    origin: str,
    destination: str,
    start_date: str,
    end_date: str,
    timezone: str,
    base_currency: str = "CNY",
    fixed_events: list | None = None,
    max_candidates: int = MAX_PER_CATEGORY,
) -> DemoOptions:
    """调用 LIVE 适配器，组装与 MOCK 相同形状的 ``DemoOptions``。

    - 航班：若跨天优先查往返（round-trip），无结果/失败时自动降级单程（one-way）；
    - 酒店：Hotelbeds availability（limit = max_candidates）；
    - 路线：当存在 fixed_events 时，调用 LiveRouteAdapter（OSRM + 城市机场基准兜底）；
    - 汇率：按用户预算币种 base_currency 一次拉取全部主流货币。
    """
    hotel_dest_code = resolve_destination_code(destination)
    if hotel_dest_code is None:
        raise AdapterError(
            f"Unsupported destination {destination!r} for live hotel search. "
            "Try a major city name or IATA code (e.g. London, Tokyo, Paris, New York)."
        )

    ignav = IgnavAdapter()
    hotelbeds = HotelbedsAdapter()
    fx = LiveFxAdapter()
    try:
        transport: list[Transport] = []
        if end_date > start_date:
            try:
                transport = ignav.search_round_trip(
                    origin, destination, start_date, end_date, limit=max_candidates
                )
            except AdapterError as exc:
                logger.warning("Ignav round-trip failed, falling back to one-way: %s", exc)
        if not transport:
            transport = ignav.search_one_way(origin, destination, start_date, limit=max_candidates)
        lodging = hotelbeds.search_hotels(
            hotel_dest_code, start_date, end_date, limit=max_candidates
        )
        fx_rates = fx.rates(base_currency=base_currency)
    finally:
        ignav.close()
        hotelbeds.close()
        fx.close()

    routes = _estimate_live_routes(destination, fixed_events)
    fixture = load_fixture()
    return DemoOptions(
        transport=transport[:max_candidates],
        lodging=lodging[:max_candidates],
        routes=routes,
        fx_rates=fx_rates,
        budget_defaults=BudgetDefaults.model_validate(fixture["budget_defaults"]),
    )


def load_demo_options(
    origin: str,
    destination: str,
    start_date: str,
    end_date: str,
    timezone: str,
    base_currency: str = "CNY",
    fixed_events: list | None = None,
    max_candidates: int = MAX_PER_CATEGORY,
) -> DemoOptions:
    """检索某目的地的候选。

    LIVE 就绪时优先走真实供应商：
    - 若目的地为东京演示夹具支持城市，失败或空结果时回退 MOCK（mode 变回 MOCK，前端可见）；
    - 若目的地不在 MOCK 夹具中，则直接抛出清晰可读的 AdapterError，避免静默返回空列表
      导致下游报含糊的 "Not enough candidates"。
    """
    fixture = load_fixture()
    is_mock_city = destination.casefold() == fixture["meta"]["destination"].casefold()

    if _live_ready():
        try:
            live = _load_live_options(
                origin,
                destination,
                start_date,
                end_date,
                timezone,
                base_currency=base_currency,
                fixed_events=fixed_events,
                max_candidates=max_candidates,
            )
            if live.transport and live.lodging:
                return live
            if live.transport or live.lodging:
                if not is_mock_city:
                    missing = "flights" if not live.transport else "hotels"
                    raise AdapterError(
                        f"Live providers returned no {missing} for {origin} -> {destination} "
                        f"({start_date} to {end_date})."
                    )
                return live
            if not is_mock_city:
                raise AdapterError(
                    f"Live providers returned no flights or hotels for {origin} -> {destination} "
                    f"({start_date} to {end_date})."
                )
            logger.warning("LIVE providers returned empty options, falling back to MOCK.")
        except AdapterError as exc:
            if not is_mock_city:
                raise
            logger.warning("LIVE providers failed, falling back to MOCK: %s", exc)

    if not is_mock_city:
        # 无候选时四个数组返回 []，budget_defaults 仍必返。
        return DemoOptions(
            budget_defaults=BudgetDefaults.model_validate(fixture["budget_defaults"])
        )
    case = demo_case()
    options = _options_from_case(case) if case else _options_from_fixture(demo_clock())
    first, last = date.fromisoformat(start_date), date.fromisoformat(end_date)
    zone = ZoneInfo(timezone)

    def within_trip(flight: Transport) -> bool:
        if flight.arrive_utc is None:
            return False
        return all(
            first <= parse_utc(stamp).astimezone(zone).date() <= last
            for stamp in (flight.depart_utc, flight.arrive_utc) if stamp is not None
        )

    options.transport = [flight for flight in options.transport if within_trip(flight)][:MAX_PER_CATEGORY]
    return options


__all__ = ["AdapterBase", "load_demo_options"]
