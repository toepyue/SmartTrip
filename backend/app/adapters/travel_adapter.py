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

from app.adapters.base import (
    AdapterBase,
    demo_case,
    demo_clock,
    envelope,
    example_options,
    load_fixture,
    parse_utc,
)
from app.agent.state import BudgetDefaults, DemoOptions, Fx, Lodging, Route, Transport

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


def load_demo_options(
    origin: str,
    destination: str,
    start_date: str,
    end_date: str,
    timezone: str,
) -> DemoOptions:
    """检索某目的地的候选（MVP 仅东京），五个入参均为字符串。"""
    fixture = load_fixture()
    if destination.casefold() != fixture["meta"]["destination"].casefold():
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
