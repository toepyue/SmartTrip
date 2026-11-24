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

from app.calculation.schemas import CalculateBudgetRequest, CalculateBudgetResponse


def calculate_budget(request: CalculateBudgetRequest) -> CalculateBudgetResponse:
    """P1 待实现：见 docs/03-data-and-api-contracts.md 第 3.1 节与测试 test_calculation_contracts.py。"""
    raise NotImplementedError("calculate_budget 待 P1 实现")
