"""Agent 运行状态与交接契约模型（P1 负责）。

集中定义 P1 编排层与 P2/P4 之间交接的数据形状：
  - Run：运行状态（docs/09「启动、轮询与前端调用」的固定响应形状）
  - ConfirmedInput / DemoOptions / Draft：孙→唐、唐→王的交接对象

金额/汇率用十进制字符串，时间戳用 UTC ISO8601，当地日期用 YYYY-MM-DD。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from app.calculation.schemas import ValidateItineraryResponse

# ---- 运行状态 ----

RunStatus = Literal["Queued", "Running", "Completed", "Needs attention", "Failed", "Canceled"]
PlannerMode = Literal["deterministic_demo", "llm_react", "live_flights", "live_flights_ai"]


class Run(BaseModel):
    """docs/09 规定的 Run 固定响应形状，所有键必返。"""

    run_id: str
    trip_id: str
    input_version_id: str
    status: RunStatus = "Queued"
    planner_mode: PlannerMode = "deterministic_demo"
    version_id: str | None = None
    external_calls_count: int = 0
    model_calls_count: int = 0
    repair_attempts: int = 0
    estimated_cost_usd: str = "0.00"
    failure_reason: str | None = None


# 东京演示夹具的受控时钟基准（docs/09：样例固定在 2026-11-16T00:00:00Z 观测与校验）。
# 孙的受控时钟接入前，确定性规划器统一使用此基准，保证演示与测试可复现。
DEMO_BASELINE = "2026-11-16T00:00:00Z"


def demo_now() -> datetime:
    return datetime.fromisoformat(DEMO_BASELINE).replace(tzinfo=timezone.utc)


# ---- 交接模型（孙 -> 唐 -> 王）----


class Meta(BaseModel):
    """证据元数据（docs/09 Meta）。

    ``raw`` 保存夹具条目的原始字段，仅用于组装版本证据的 ``payload``，
    不参与 ``DemoOptions`` 的 JSON 序列化（GET /options 不暴露）。
    """

    source_id: str
    observed_at: str
    expires_at: str
    mode: str = "MOCK"
    raw: dict = Field(default_factory=dict, exclude=True)


class Transport(Meta):
    price: str | None
    currency: str
    depart_utc: str | None = None
    arrive_utc: str | None = None
    # LIVE（Ignav）新增的展示字段，MOCK 夹具不填、默认 None，不影响现有行为。
    airline: str | None = None
    flight_number: str | None = None
    depart_airport: str | None = None
    arrive_airport: str | None = None
    duration_minutes: int | None = None
    stops: int | None = None
    cabin_class: str | None = None
    # LIVE 往返航班返程展示字段（MOCK 夹具不填、默认 None）。
    return_depart_utc: str | None = None
    return_arrive_utc: str | None = None
    return_flight_number: str | None = None
    return_depart_airport: str | None = None
    return_arrive_airport: str | None = None
    return_duration_minutes: int | None = None
    return_stops: int | None = None
    booking_url: str | None = None


class Lodging(Meta):
    price_per_night: str
    nights: int
    total: str
    currency: str
    # 通勤/市内交通是 SmartTrip 派生字段，真实酒店 API 不提供 → LIVE 下为 None。
    commute_to_office_min: int | None = None
    local_transport_total: str | None = None
    # LIVE（Hotelbeds）新增的展示字段，MOCK 夹具不填、默认 None。
    name: str | None = None
    hotel_code: str | None = None
    room_type: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    zone_name: str | None = None


class Route(Meta):
    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from")
    to: str
    duration_min: int


class Fx(Meta):
    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from")
    to: str
    rate: str


class BudgetDefaults(BaseModel):
    meals: dict[str, str]
    contingency: dict[str, str]


class DemoOptions(BaseModel):
    """孙的 load_demo_options 返回的候选合集（docs/09 最小数据集）。"""

    transport: list[Transport] = []
    lodging: list[Lodging] = []
    routes: list[Route] = []
    fx_rates: list[Fx] = []
    budget_defaults: BudgetDefaults


class FixedEvent(BaseModel):
    id: str
    title: str
    start_utc: str
    end_utc: str
    tz: str
    location: str | None = None
    locked: bool = True


class ConfirmedInput(BaseModel):
    """孙的 get_confirmed_input 返回的已确认输入（确认请求字段 + 身份字段）。"""

    trip_id: str
    input_version_id: str
    version_num: int
    status: str  # "confirmed"
    origin: str
    destination: str
    start_date: str
    end_date: str
    timezone: str
    budget_amount: str
    currency: str
    fixed_events: list[FixedEvent] = []
    preferences: list[str] = []


VersionItemType = Literal["flight", "lodging", "fixed_event", "activity", "photo_spot", "transit"]
SourceBadge = Literal["LIVE", "MOCK", "AI_SUGGESTED", "ESTIMATED", "USER"]


class VersionItem(BaseModel):
    """候选版本中的行程条目（docs/09 VersionItem）。

    新增的展示/活动/通勤字段全部可选；为 None 时不序列化，保证 MOCK 基线输出与契约样例逐字节一致。
    """

    item_id: str
    title: str
    start_utc: str
    end_utc: str
    tz: str
    locked: bool = False
    evidence_ids: list[str] = []
    item_type: VersionItemType | None = None
    location: str | None = None
    notes: str | None = None
    source_badge: SourceBadge | None = None
    transit_details: dict[str, Any] | None = None

    @model_serializer(mode="plain")
    def _serialize(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "item_id": self.item_id,
            "title": self.title,
            "start_utc": self.start_utc,
            "end_utc": self.end_utc,
            "tz": self.tz,
            "locked": self.locked,
            "evidence_ids": list(self.evidence_ids),
        }
        if self.item_type is not None:
            out["item_type"] = self.item_type
        if self.location is not None:
            out["location"] = self.location
        if self.notes is not None:
            out["notes"] = self.notes
        if self.source_badge is not None:
            out["source_badge"] = self.source_badge
        if self.transit_details is not None:
            out["transit_details"] = self.transit_details
        return out


class Source(Meta):
    """候选版本中的证据来源（docs/09 Source）。"""

    category: str
    payload: dict = {}


class Draft(BaseModel):
    """唐交给孙 finish_candidate 的候选草案（items + validation + evidence）。"""

    items: list[VersionItem] = []
    validation: ValidateItineraryResponse
    evidence: list[Source] = []
