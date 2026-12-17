"""真实汇率适配器（LIVE，P1）。

使用免 key 的 ECB 汇率源（frankfurter.app）取基础币种（默认 CNY）对各主要货币的
中间价，反推 ``X → CNY``，映射成统一 ``Fx``（含 CNY→CNY 恒等 FX-BASE）。缺某个
币种时按 BR-01 语义**不返回该项**（而非默认 0），最终由 Calculation API 判定
``UNKNOWN_FX``。
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import httpx

from app.adapters.base import AdapterError, envelope, live_clock
from app.agent.state import Fx
from app.config import settings

# 航班/酒店常以这些币种计价，演示覆盖即可，避免过多请求。
_TARGETS = ["JPY", "USD", "EUR"]


class LiveFxAdapter:
    def __init__(
        self,
        base_url: str | None = None,
        client: httpx.Client | None = None,
        clock=None,
    ):
        self.base_url = (base_url or settings.fx_live_base_url).rstrip("/")
        self.clock = clock or live_clock
        self._client = client or httpx.Client(
            base_url=self.base_url,
            timeout=settings.live_timeout_seconds,
            follow_redirects=True,  # frankfurter.app 已 301 到 frankfurter.dev/v1
        )

    def close(self) -> None:
        self._client.close()

    def rates(self, base_currency: str = "CNY") -> list[Fx]:
        base = base_currency.strip().upper() or "CNY"
        observed = self.clock()
        result = [self._identity(base, observed)]
        try:
            # 不限 to 参数：一次请求取回 ECB/Frankfurter 支持的全部主流币种（含 GBP/USD/EUR/JPY/HKD/SGD 等）。
            resp = self._client.get("/latest", params={"from": base})
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AdapterError(f"FX provider request failed: {exc}") from exc

        rates = data.get("rates") or {}
        for target, raw_rate in rates.items():
            code = str(target).strip().upper()
            if not code or code == base:
                continue
            rate_dec = Decimal(str(raw_rate))
            if rate_dec <= 0:
                continue
            inverse = (Decimal("1") / rate_dec).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
            source_id = f"FX-{code}-{base}"
            meta = envelope(source_id, "fx", observed, mode="LIVE")
            result.append(
                Fx.model_validate(
                    {
                        **meta,
                        "from_": code,
                        "to": base,
                        "rate": str(inverse),
                        "raw": {
                            "from": code,
                            "to": base,
                            "rate": str(inverse),
                            "provider": "frankfurter",
                        },
                    }
                )
            )
        return result

    def _identity(self, base_currency: str, observed) -> Fx:
        meta = envelope("FX-BASE", "fx", observed, mode="LIVE")
        return Fx.model_validate(
            {
                **meta,
                "from_": base_currency,
                "to": base_currency,
                "rate": "1",
                "raw": {"from": base_currency, "to": base_currency, "rate": "1"},
            }
        )


__all__ = ["LiveFxAdapter"]
