"""计算 API 路由（P1 负责，UC-05）。

把 calculation 模块暴露为 REST，契约见 schemas.py 与 docs/03-data-and-api-contracts.md 第 3 节：
- POST /api/v1/calculation/budget    calculate_budget
- POST /api/v1/calculation/schedule  check_schedule
- POST /api/v1/calculation/validate  validate_itinerary
"""
from fastapi import APIRouter

router = APIRouter(prefix="/api/v1/calculation", tags=["calculation"])

# P1 实现后在此定义三个端点，直接调用 app.calculation.{budget,schedule,validator}
