"""calculate_budget 实现（P1 负责）。

业务规则 BR-01：
  单项 = quantity × unit_price × 汇率，Decimal ROUND_HALF_UP 舍入到基础币种最小单位；
  对已舍入明细（含餐饮、应急金）求和一次；
  headroom = confirmed_budget - grand_total。
  缺汇率 -> UNKNOWN_FX(status=unknown)；格式错误 -> INVALID_INPUT；
  超预算 -> OVER_BUDGET(status=fail)；缺价格 -> MISSING_PRICE(status=unknown)。
  严禁使用 float；严禁把缺失值默认为 0。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.calculation.schemas import (
    CalculateBudgetRequest,
    CalculateBudgetResponse,
    LineTotal,
)

# 基础币种最小单位（小数位）。未列出的币种默认 2 位。
CURRENCY_DECIMALS: dict[str, int] = {
    "CNY": 2,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "JPY": 0,
    "KRW": 0,
}


def _decimals(currency: str) -> int:
    return CURRENCY_DECIMALS.get(currency.upper(), 2)


def _quantize_money(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def _format_money(value: Decimal, decimals: int) -> str:
    # value 已按 ROUND_HALF_UP 量化到 decimals 位，f-string 仅补零，不再二次舍入
    return f"{value:.{decimals}f}"


def calculate_budget(request: CalculateBudgetRequest) -> CalculateBudgetResponse:
    base = request.base_currency
    decimals = _decimals(base)

    def _error(error_code: str) -> CalculateBudgetResponse:
        return CalculateBudgetResponse(status="unknown", error_code=error_code, base_currency=base)

    # 基础币种与每条明细币种的汇率都必须存在（缺汇率绝不默认为 0）
    if base not in request.fx_rates:
        return _error("UNKNOWN_FX")

    try:
        confirmed_budget = Decimal(request.confirmed_budget) if request.confirmed_budget is not None else None
    except InvalidOperation:
        return _error("INVALID_INPUT")
    if confirmed_budget is not None and not confirmed_budget.is_finite():
        return _error("INVALID_INPUT")

    line_totals: list[LineTotal] = []
    category_sums: dict[str, Decimal] = {}
    grand_total = Decimal("0")

    for line in request.lines:
        rate = request.fx_rates.get(line.currency)
        if rate is None:
            return _error("UNKNOWN_FX")

        if line.unit_price is None or line.unit_price.strip() == "":
            return _error("MISSING_PRICE")

        try:
            unit_price = Decimal(line.unit_price)
            fx_rate = Decimal(rate.rate)
        except InvalidOperation:
            return _error("INVALID_INPUT")

        if not (unit_price.is_finite() and fx_rate.is_finite()):
            return _error("INVALID_INPUT")
        if unit_price < 0 or fx_rate < 0:
            return _error("INVALID_INPUT")

        amount = _quantize_money(
            Decimal(line.quantity) * unit_price * fx_rate, decimals
        )
        line_totals.append(
            LineTotal(item_id=line.item_id, amount_base=_format_money(amount, decimals))
        )
        category_sums[line.category] = (
            category_sums.get(line.category, Decimal("0")) + amount
        )
        grand_total += amount

    headroom = confirmed_budget - grand_total if confirmed_budget is not None else None
    category_totals = {
        cat: _format_money(total, decimals) for cat, total in category_sums.items()
    }

    if confirmed_budget is not None and grand_total > confirmed_budget:
        return CalculateBudgetResponse(
            status="fail",
            error_code="OVER_BUDGET",
            base_currency=base,
            line_totals=line_totals,
            category_totals=category_totals,
            grand_total=_format_money(grand_total, decimals),
            headroom=_format_money(headroom, decimals) if headroom is not None else None,
        )

    return CalculateBudgetResponse(
        status="pass",
        error_code=None,
        base_currency=base,
        line_totals=line_totals,
        category_totals=category_totals,
        grand_total=_format_money(grand_total, decimals),
        headroom=_format_money(headroom, decimals) if headroom is not None else None,
    )
