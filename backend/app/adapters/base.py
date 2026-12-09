"""适配器公共契约与证据溯源封装（P1 唐独彪 负责实现）。

每个带价格/时间的返回项必须满足 BR-05：
  - source_id：证据 ID（如 T-12、H-07、R-04、FX-01）
  - observed_at：观测时间（UTC，来自受控时钟）
  - expires_at：过期时间（按类别 TTL，见 config.settings）
  - mode：MVP 恒为 "MOCK"
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Evidence:
    """证据溯源元数据。所有 adapter 返回值都应内嵌本结构。"""

    source_id: str
    observed_at: str  # UTC ISO8601
    expires_at: str  # UTC ISO8601
    mode: str = "MOCK"


class AdapterError(Exception):
    """适配器统一异常：外部服务不可用 / 证据缺失时抛出。"""


class AdapterBase:
    """适配器基类：P1 唐独彪 在此实现 fixture 加载、受控时钟注入与 TTL 计算。"""
