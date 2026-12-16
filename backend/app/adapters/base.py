"""适配器公共契约与证据溯源封装（P1 唐独彪 负责实现）。

每个带价格/时间的返回项必须满足 BR-05：
  - source_id：证据 ID（如 T-12、H-07、R-04、FX-01）
  - observed_at：观测时间（UTC，来自受控时钟）
  - expires_at：过期时间（按类别 TTL，见 config.settings）
  - mode：MVP 恒为 "MOCK"

首轮为 Mock-First：原始样例由孙琮贺维护在 ``fixtures/tokyo.json``；
设置 ``SMARTTRIP_DEMO_CASE`` 时改用 ``docs/examples/tokyo-first-round.json``
中对应场景（baseline / transfer_conflict / missing_fx）的候选与时钟。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from app.config import settings

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "tokyo.json"
EXAMPLES_PATH = Path(__file__).resolve().parents[3] / "docs" / "examples" / "tokyo-first-round.json"
DEMO_CASE_ENV = "SMARTTRIP_DEMO_CASE"
DEMO_CASES = ("baseline", "transfer_conflict", "missing_fx")


@dataclass(frozen=True)
class Evidence:
    """证据溯源元数据。所有 adapter 返回值都应内嵌本结构。"""

    source_id: str
    observed_at: str  # UTC ISO8601
    expires_at: str  # UTC ISO8601
    mode: str = "MOCK"


class AdapterError(Exception):
    """适配器统一异常：外部服务不可用 / 证据缺失时抛出。"""


# 每类证据的 TTL（BR-05，见 config.settings）
_TTL_BY_CATEGORY: dict[str, timedelta] = {
    "transport": timedelta(minutes=settings.ttl_transport_minutes),
    "lodging": timedelta(minutes=settings.ttl_lodging_minutes),
    "route": timedelta(minutes=settings.ttl_route_minutes),
    "weather": timedelta(minutes=settings.ttl_weather_minutes),
    "fx": timedelta(hours=settings.ttl_fx_hours),
}


def parse_utc(value: str) -> datetime:
    """解析 UTC ISO8601（接受 ``Z`` 后缀），返回带时区的 datetime。"""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise AdapterError(f"Invalid UTC timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise AdapterError(f"Timestamp must include a UTC offset: {value!r}")
    return parsed.astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@lru_cache(maxsize=1)
def load_fixture() -> dict:
    """读取孙琮贺维护的东京原始样例（只读）。"""
    try:
        return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdapterError(f"Unable to load demo fixture: {exc}") from exc


@lru_cache(maxsize=1)
def load_examples() -> dict:
    """读取三例共享样例（只读）。"""
    try:
        return json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdapterError(f"Unable to load shared examples: {exc}") from exc


def demo_case() -> str | None:
    """当前演示场景；未设置时返回 None（使用默认夹具）。"""
    case = os.getenv(DEMO_CASE_ENV, "").strip()
    if not case:
        return None
    if case not in DEMO_CASES:
        raise AdapterError(
            f"Unknown {DEMO_CASE_ENV}={case!r}; expected one of {', '.join(DEMO_CASES)}."
        )
    return case


def demo_clock() -> datetime:
    """可复现的受控时钟：场景样例的 clock_utc，否则夹具观测基准。"""
    case = demo_case()
    if case is not None:
        return parse_utc(load_examples()["clock_utc"])
    return parse_utc(load_fixture()["meta"]["observed_at_baseline"])


def live_clock() -> datetime:
    """真实观测时钟（UTC now）。LIVE 适配器使用；测试可注入自定义时钟。"""
    return datetime.now(timezone.utc)


def live_ready() -> bool:
    """LIVE 是否就绪：开关打开且供应商凭据齐全（缺一即回退 MOCK）。"""
    if os.getenv("SMARTTRIP_LIVE", "").strip().lower() not in {"1", "true", "yes", "on"}:
        return False
    return all(
        os.getenv(name, "")
        for name in (
            "IGNAV_API_KEY",
            "HOTELBEDS_API_KEY",
            "HOTELBEDS_API_SECRET",
            "HOTELBEDS_CLIENT_CERT_PATH",
            "HOTELBEDS_CLIENT_KEY_PATH",
        )
    )


def llm_ready() -> bool:
    """是否配置了可用的 DeepSeek LLM API Key。"""
    return bool(os.getenv("DEEPSEEK_API_KEY", "").strip())


def example_options(case: str) -> tuple[dict, datetime]:
    """返回场景的候选合集与观测时钟。"""
    examples = load_examples()
    try:
        options = examples["cases"][case]["options"]
    except KeyError as exc:
        raise AdapterError(f"Missing example options for case {case!r}.") from exc
    return options, parse_utc(examples["clock_utc"])


def envelope(
    source_id: str,
    category: str,
    observed_at: datetime | None = None,
    mode: str = "MOCK",
) -> dict[str, str]:
    """构造带 ``source_id`` / ``observed_at`` / ``expires_at`` / ``mode`` 的元数据。

    LIVE 适配器传 ``mode="LIVE"``；其余行为与 MOCK 完全一致（TTL 同 BR-05）。
    """
    if category not in _TTL_BY_CATEGORY:
        raise AdapterError(f"No evidence TTL configured for category {category!r}.")
    observed = observed_at or demo_clock()
    return {
        "source_id": source_id,
        "observed_at": format_utc(observed),
        "expires_at": format_utc(observed + _TTL_BY_CATEGORY[category]),
        "mode": mode,
    }


class AdapterBase:
    """适配器基类：fixture 加载、受控时钟注入与 TTL 计算。"""

    category: str = ""

    def __init__(self, clock: datetime | None = None):
        self._clock = clock

    @property
    def clock(self) -> datetime:
        return self._clock or demo_clock()

    def evidence(self, source_id: str, mode: str = "MOCK") -> Evidence:
        meta = envelope(source_id, self.category, self.clock, mode=mode)
        return Evidence(**meta)
