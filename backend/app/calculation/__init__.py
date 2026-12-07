"""确定性计算内核（P1 负责）。

本模块是 SmartTrip 的"确定性心脏"：所有金额、汇率、时区、时间冲突、换乘缓冲
与证据过期检查都必须在此完成，绝不依赖 LLM。三个对外接口：
  - calculate_budget     预算汇总（BR-01）
  - check_schedule       时间可行性（BR-02/03/04）
  - validate_itinerary   综合校验 + 证据新鲜度（BR-05）+ input_hash

契约定义见 schemas.py。
"""
from app.calculation.budget import calculate_budget
from app.calculation.schedule import check_schedule
from app.calculation.validator import validate_itinerary

__all__ = ["calculate_budget", "check_schedule", "validate_itinerary"]
