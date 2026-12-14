"""LIVE 第三方适配器（P1 唐独彪 负责）。

与 ``adapters/`` 下的 MOCK fixture 适配器并列：把真实供应商（Ignav 航班 /
Hotelbeds 酒店 / 免 key 汇率源）的响应映射成系统统一数据模型，证据标注
``mode="LIVE"``。所有适配器都接受可注入的 ``httpx.Client`` 与时钟，便于
用 mock HTTP 做确定性单元测试；任何 HTTP 错误/超时/空结果统一抛
``AdapterError``，由 ``travel_adapter.load_demo_options`` 回退 MOCK。
"""
from __future__ import annotations

__all__ = ["IgnavAdapter", "HotelbedsAdapter", "LiveFxAdapter"]
