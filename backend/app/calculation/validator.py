"""validate_itinerary 实现（P1 负责）。

组合 calculate_budget + check_schedule + 证据新鲜度（BR-05，基于受控时钟：
交通/住宿 <=30min，路线/天气 <=60min，汇率 <=24h），映射总体状态：
  任一强制规则 fail      -> "Invalid"
  否则任一强制规则 unknown -> "Needs attention"
  全部强制规则 pass       -> "Valid against evidence"
并返回规范化输入的 SHA-256 作为 input_hash（可复现性，AT-05）。
"""
from __future__ import annotations

from app.calculation.schemas import ValidateItineraryRequest, ValidateItineraryResponse


def validate_itinerary(request: ValidateItineraryRequest) -> ValidateItineraryResponse:
    """P1 待实现：见 docs/03-data-and-api-contracts.md 第 3.3 节与测试 test_calculation_contracts.py。"""
    raise NotImplementedError("validate_itinerary 待 P1 实现")
