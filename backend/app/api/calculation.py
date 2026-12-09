"""计算 API 路由（P1 负责，UC-05）。

把 calculation 模块暴露为 REST，契约见 schemas.py 与 docs/03-data-and-api-contracts.md 第 3 节：
- POST /api/v1/calculation/budget    calculate_budget
- POST /api/v1/calculation/schedule  check_schedule
- POST /api/v1/calculation/validate  validate_itinerary

纯确定性计算，不读写行程数据，因此不要求 X-Session-Id（NFR-S1 仅约束行程相关接口）。
输入格式错误（INVALID_INPUT / INVALID_TIME）映射为 HTTP 400；
业务结果（UNKNOWN_FX / OVER_BUDGET / MISSING_PRICE / INCOMPLETE_EVIDENCE）随 200 返回，
由响应体中的 status 字段表达 pass / fail / unknown。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.calculation import calculate_budget, check_schedule, validate_itinerary
from app.calculation.schemas import (
    CalculateBudgetRequest,
    CalculateBudgetResponse,
    CheckScheduleRequest,
    CheckScheduleResponse,
    ValidateItineraryRequest,
    ValidateItineraryResponse,
)

router = APIRouter(prefix="/api/v1/calculation", tags=["calculation"])

# 输入错误码 -> HTTP 400（语义校验失败，区别于业务上的 fail/unknown）
_HTTP_400_ERRORS = {
    "INVALID_INPUT": ("Invalid request field.", None),
    "INVALID_TIME": ("Invalid or ambiguous local time.", "items"),
}


def _raise_for_input_error(error_code: str | None) -> None:
    if error_code in _HTTP_400_ERRORS:
        message, field = _HTTP_400_ERRORS[error_code]
        raise HTTPException(
            status_code=400,
            detail={"code": error_code, "message": message, "field": field},
        )


@router.post("/budget", response_model=CalculateBudgetResponse)
def post_budget(request: CalculateBudgetRequest) -> CalculateBudgetResponse:
    resp = calculate_budget(request)
    _raise_for_input_error(resp.error_code)
    return resp


@router.post("/schedule", response_model=CheckScheduleResponse)
def post_schedule(request: CheckScheduleRequest) -> CheckScheduleResponse:
    resp = check_schedule(request)
    _raise_for_input_error(resp.error_code)
    return resp


@router.post("/validate", response_model=ValidateItineraryResponse)
def post_validate(request: ValidateItineraryRequest) -> ValidateItineraryResponse:
    return validate_itinerary(request)
