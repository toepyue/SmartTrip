"""计算 API 强类型输入/输出契约（契约文件 1）。

⚠️ 本文件是 P1/P2/P4 的共享契约，字段改动必须同步全组并更新对应测试。

金额一律用十进制字符串表示（如 "4800.00"），严禁 float；时间戳一律
UTC ISO8601 字符串，展示时区用 IANA 标识符（如 "Asia/Tokyo"）。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---- 通用状态与错误码 ----

RuleStatus = Literal["pass", "fail", "unknown"]

OverallStatus = Literal["Valid against evidence", "Invalid", "Needs attention"]

# calculate_budget / check_schedule 的错误码
ERROR_UNKNOWN_FX = "UNKNOWN_FX"
ERROR_INVALID_INPUT = "INVALID_INPUT"
ERROR_OVER_BUDGET = "OVER_BUDGET"
ERROR_MISSING_PRICE = "MISSING_PRICE"
ERROR_INCOMPLETE_EVIDENCE = "INCOMPLETE_EVIDENCE"
ERROR_INVALID_TIME = "INVALID_TIME"


# =====================================================================
# calculate_budget
# =====================================================================

class BudgetLine(BaseModel):
    """一条费用明细。unit_price 为该条目计价币种下的单价（十进制字符串）。"""

    item_id: str
    category: str  # transport | lodging | local | meals | contingency | ...
    quantity: int = Field(ge=0)
    unit_price: str | None  # 必传但可显式 null（null -> MISSING_PRICE）
    currency: str
    evidence_id: str


class FxRate(BaseModel):
    """某个币种 -> 基础币种的汇率（带日期与证据溯源）。"""

    rate: str  # 十进制字符串，如 "0.048"
    evidence_id: str
    observed_at: str  # UTC ISO8601


class CalculateBudgetRequest(BaseModel):
    base_currency: str
    confirmed_budget: str | None  # 确认预算（基础币种，十进制字符串）
    lines: list[BudgetLine]
    fx_rates: dict[str, FxRate]  # key 为币种代码，须含 base_currency


class LineTotal(BaseModel):
    item_id: str
    amount_base: str  # 换算为基础币种并 round-half-up 后的金额


class CalculateBudgetResponse(BaseModel):
    status: RuleStatus
    error_code: str | None = None
    base_currency: str
    line_totals: list[LineTotal] = []
    category_totals: dict[str, str] = {}
    grand_total: str | None = None
    headroom: str | None = None  # confirmed_budget - grand_total


# =====================================================================
# check_schedule
# =====================================================================

class TimedItem(BaseModel):
    """一条带时间与地点的行程条目（含固定日程）。"""

    item_id: str
    start_utc: str
    end_utc: str
    tz: str  # IANA 时区，用于展示与本地时间合法性校验
    location: str | None = None
    locked: bool = False  # 固定日程为 True，不可移动


class RouteEvidence(BaseModel):
    """两相邻条目之间的有据路线耗时。"""

    from_item_id: str
    to_item_id: str
    duration_min: int = Field(ge=0)
    evidence_id: str


class LodgingStay(BaseModel):
    """一条住宿记录，用于校验是否覆盖每个必需过夜日期。"""

    stay_id: str
    date: str  # YYYY-MM-DD（当地日期）
    evidence_id: str


class CheckScheduleRequest(BaseModel):
    start_date: str  # YYYY-MM-DD
    end_date: str  # YYYY-MM-DD
    timezone: str  # IANA
    items: list[TimedItem]
    routes: list[RouteEvidence] = []
    buffer_min: int = Field(default=15, ge=0)  # 默认市内缓冲
    required_overnight_dates: list[str] = []  # 需住宿覆盖的日期
    lodging_stays: list[LodgingStay] = []
    consecutive_lodging_nights: int | None = Field(default=None, ge=0)  # 从出发日算起的连续住宿报价


class RuleResult(BaseModel):
    rule_id: str  # 如 "BR-02.overlap", "BR-03.transfer", "BR-04.overnight"
    status: RuleStatus
    affected_item_ids: list[str] = []
    message: str | None = None


class CheckScheduleResponse(BaseModel):
    status: RuleStatus
    error_code: str | None = None
    rule_results: list[RuleResult] = []


# =====================================================================
# validate_itinerary
# =====================================================================

class ValidateItineraryRequest(BaseModel):
    """组合校验：预算 + 日程 + 证据新鲜度。"""

    budget: CalculateBudgetRequest
    schedule: CheckScheduleRequest
    # 证据新鲜度检查所需的观察时间与类别（相对受控时钟）
    evidence: list["EvidenceFreshness"] = []


class EvidenceFreshness(BaseModel):
    evidence_id: str
    category: Literal["transport", "lodging", "route", "weather", "fx", "calendar"]
    observed_at: str  # UTC ISO8601


class ValidateItineraryResponse(BaseModel):
    status: OverallStatus
    reasons: list[str] = []  # 每条 fail/unknown 的可读原因
    assumptions: list[str] = []  # 声明的假设（如调低缓冲需人工复核）
    input_hash: str  # 规范化输入的 SHA-256，用于可复现性校验
    budget: CalculateBudgetResponse | None = None
    schedule: CheckScheduleResponse | None = None


ValidateItineraryRequest.model_rebuild()
