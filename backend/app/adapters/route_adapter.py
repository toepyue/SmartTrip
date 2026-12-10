"""路线耗时与天气适配器（P1 唐独彪 负责）。

提供有据可查的路线耗时；天气沿用同一 TTL 类别，首轮不参与规划。
"""
from __future__ import annotations

from app.adapters.travel_adapter import load_demo_options
from app.agent.state import Route
from app.adapters.base import load_fixture


def search_routes(
    from_location: str | None = None,
    to_location: str | None = None,
) -> list[Route]:
    """检索路线候选；可按起点/终点过滤（大小写不敏感）。"""
    fixture = load_fixture()["meta"]
    routes = load_demo_options(
        fixture["origin"], fixture["destination"],
        fixture["start_date"], fixture["end_date"], fixture["timezone"],
    ).routes
    if from_location is not None:
        routes = [route for route in routes if route.from_.casefold() == from_location.casefold()]
    if to_location is not None:
        routes = [route for route in routes if route.to.casefold() == to_location.casefold()]
    return routes


def get_route(from_location: str, to_location: str) -> Route | None:
    routes = search_routes(from_location, to_location)
    return routes[0] if routes else None
