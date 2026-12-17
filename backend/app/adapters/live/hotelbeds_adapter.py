"""Hotelbeds 酒店适配器（LIVE，P1）。

认证：Header ``Api-key`` + ``X-Signature``（``SHA256(API_KEY + API_SECRET + Unix秒)``，
十六进制小写）。测试环境 Base URL 为 ``https://api.test.hotelbeds.com``，免费额度约
每天 50 次，因此本适配器不做任何重试/轮询，一次请求即返回。

映射规则：把可用性响应（``hotels[] → rooms[] → rates[]``）压平成统一 ``Lodging``，
每家酒店取首个可售房型/价格；``total = price_per_night × nights``（Decimal，
ROUND_HALF_UP）。通勤与市内交通是 SmartTrip 派生字段，真实 API 不提供 → 置 None，
由确定性规划器空值降级处理。
"""
from __future__ import annotations

import hashlib
import ssl
import time
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import certifi
import httpx

from app.adapters.base import AdapterError, envelope, live_clock
from app.agent.state import Lodging
from app.config import settings

MAX_PER_CATEGORY = 3
_BACKEND_DIR = Path(__file__).resolve().parents[3]


def _resolve_cert_path(raw: str) -> str:
    """解析证书/私钥路径：兼容绝对路径、~ 展开，以及相对 backend/ 或仓库根目录的路径。"""
    if not raw:
        return ""
    path = Path(raw).expanduser()
    if path.is_absolute() or path.exists():
        return str(path)
    for base in (_BACKEND_DIR, _BACKEND_DIR.parent):
        candidate = base / path
        if candidate.exists():
            return str(candidate)
    return str(path)


def _amount(value) -> str:
    """把 JSON 数值规范成两位小数字符串（Decimal，ROUND_HALF_UP）。"""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class HotelbedsAdapter:
    def __init__(
        self,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str | None = None,
        cert_path: str | None = None,
        key_path: str | None = None,
        key_password: str | None = None,
        client: httpx.Client | None = None,
        clock=None,
    ):
        self.api_key = api_key or settings.hotelbeds_api_key
        self.api_secret = api_secret or settings.hotelbeds_api_secret
        self.base_url = (base_url or settings.hotelbeds_mtls_base_url).rstrip("/")
        self.cert_path = _resolve_cert_path(cert_path or settings.hotelbeds_client_cert_path)
        self.key_path = _resolve_cert_path(key_path or settings.hotelbeds_client_key_path)
        self.key_password = key_password or settings.hotelbeds_client_key_password
        self.clock = clock or live_clock
        self._client = client or self._build_client()

    def _build_client(self) -> httpx.Client:
        kwargs: dict = {"base_url": self.base_url, "timeout": settings.live_timeout_seconds}
        ctx = self._ssl_context()
        if ctx is not None:
            # httpx 的 cert 参数不支持带密码的加密私钥；改用已加载客户端证书的
            # SSLContext 传给 verify，实现 mTLS（服务端证书校验仍由系统 CA 完成）。
            kwargs["verify"] = ctx
        return httpx.Client(**kwargs)

    def _ssl_context(self) -> ssl.SSLContext | None:
        if not self.cert_path or not self.key_path:
            return None
        # 用 certifi 的 CA 包校验服务端证书（Amazon/Starfield 链；系统 OpenSSL 信任库
        # 可能缺 Amazon Root CA 1），同时加载客户端证书实现 mTLS。
        ctx = ssl.create_default_context(cafile=certifi.where())
        try:
            ctx.load_cert_chain(
                certfile=self.cert_path,
                keyfile=self.key_path,
                password=self.key_password or None,
            )
        except (OSError, ssl.SSLError) as exc:
            raise AdapterError(f"Failed to load Hotelbeds mTLS certificate: {exc}") from exc
        return ctx

    def close(self) -> None:
        self._client.close()

    def _signature(self, timestamp: int) -> str:
        payload = f"{self.api_key}{self.api_secret}{timestamp}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _headers(self) -> dict[str, str]:
        timestamp = int(time.time())
        return {
            "Accept": "application/json",
            "Api-key": self.api_key,
            "X-Signature": self._signature(timestamp),
        }

    def search_hotels(
        self,
        destination_code: str,
        check_in: str,
        check_out: str,
        adults: int = 1,
        rooms: int = 1,
        children: int = 0,
        limit: int = MAX_PER_CATEGORY,
    ) -> list[Lodging]:
        """按目的地与入住区间检索可用酒店（POST hotel-api/1.0/hotels）。

        ``destination_code`` 是 Hotelbeds 的 Atlas 目的地码（非 IATA / 城市名），
        由 ``destination_codes.resolve_destination_code`` 解析得到。
        """
        try:
            resp = self._client.post(
                "/hotel-api/1.0/hotels",
                headers=self._headers(),
                json={
                    "stay": {"checkIn": check_in, "checkOut": check_out},
                    "occupancies": [{"rooms": rooms, "adults": adults, "children": children}],
                    "destination": {"code": destination_code},
                },
            )
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:
            raise AdapterError(f"Hotelbeds request failed: {exc}") from exc
        except ValueError as exc:
            raise AdapterError("Hotelbeds returned non-JSON response.") from exc
        return self._to_lodgings(data, check_in, check_out, limit=limit)

    def _to_lodgings(
        self, data: dict, check_in: str, check_out: str, limit: int = MAX_PER_CATEGORY
    ) -> list[Lodging]:
        nights = (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
        if nights <= 0:
            raise AdapterError("Invalid stay: checkOut must be after checkIn.")
        observed = self.clock()
        # 响应形如 {"hotels": {"hotels": [...], "total": N}}：外层是对象，内层才是数组。
        hotels = (data.get("hotels") or {}).get("hotels", [])
        result: list[Lodging] = []
        for hotel in hotels[:limit]:
            lodging = self._lodging(hotel, nights, observed)
            if lodging is not None:
                result.append(lodging)
        return result

    def _lodging(self, hotel: dict, nights: int, observed) -> Lodging | None:
        room = next(iter(hotel.get("rooms", [])), None)
        rate = next(iter(room.get("rates", [])) if room else [], None)
        if rate is None:
            return None

        # 当前 Booking API 的 rate 价格字段为 net（不含税费）；currency 在酒店层级。
        price_raw = rate.get("net")
        if price_raw is None:
            return None
        currency = hotel.get("currency") or rate.get("currency") or ""
        price_per_night = _amount(price_raw)
        total = str(
            (Decimal(price_per_night) * nights).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        )
        source_id = str(rate.get("rateKey") or hotel.get("code") or room.get("code"))

        lat_val: float | None = None
        lon_val: float | None = None
        try:
            if hotel.get("latitude") is not None and hotel.get("longitude") is not None:
                lat_val = float(hotel["latitude"])
                lon_val = float(hotel["longitude"])
        except (TypeError, ValueError):
            lat_val = lon_val = None
        zone_name = str(hotel.get("zoneName") or "").strip() or None

        meta = envelope(source_id, "lodging", observed, mode="LIVE")
        raw = {
            "hotel_code": hotel.get("code"),
            "name": hotel.get("name"),
            "zone_name": zone_name,
            "latitude": lat_val,
            "longitude": lon_val,
            "room_code": room.get("code"),
            "room_name": room.get("name"),
            "rateKey": rate.get("rateKey"),
            "board": rate.get("boardCode"),
            "net": rate.get("net"),
            "currency": currency,
        }
        return Lodging.model_validate(
            {
                **meta,
                "price_per_night": price_per_night,
                "nights": nights,
                "total": total,
                "currency": currency,
                "name": hotel.get("name"),
                "hotel_code": str(hotel["code"]) if hotel.get("code") is not None else None,
                "room_type": room.get("name") or room.get("code"),
                "latitude": lat_val,
                "longitude": lon_val,
                "zone_name": zone_name,
                "raw": raw,
            }
        )


__all__ = ["HotelbedsAdapter"]
