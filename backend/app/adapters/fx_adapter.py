"""汇率适配器（P1 唐独彪 负责）。

提供带观测时间的汇率（FX-01），供 ``calculate_budget`` 使用。
基础币种对统一命名为 ``FX-BASE``，原始来源保留在 payload。
"""
from __future__ import annotations

from app.adapters.base import load_fixture
from app.adapters.travel_adapter import load_demo_options
from app.agent.state import Fx


def search_fx_rates(base_currency: str | None = None) -> list[Fx]:
    fixture = load_fixture()["meta"]
    rates = load_demo_options(
        fixture["origin"], fixture["destination"],
        fixture["start_date"], fixture["end_date"], fixture["timezone"],
    ).fx_rates
    if base_currency is not None:
        rates = [rate for rate in rates if rate.to == base_currency]
    return rates


def get_fx_rate(from_currency: str, to_currency: str) -> Fx | None:
    for rate in search_fx_rates(to_currency):
        if rate.from_ == from_currency:
            return rate
    return None
