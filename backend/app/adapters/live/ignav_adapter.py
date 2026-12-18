"""Ignav 航班适配器（LIVE，P1）。

认证：HTTP Header ``X-Api-Key``。接口（以官方文档为准）：
  - POST /api/fares/one-way        单程搜索
  - POST /api/fares/round-trip     往返搜索（MVP 规划只消费去程）
  - POST /api/fares/booking-links  用 ``ignav_id`` 取购票跳转链接

映射规则：把一条 ``itinerary`` 压平成一条 ``Transport``（整体时间窗 = 首段起飞 →
末段到达；连接行程按 ``segments`` 长度推断 ``stops``）。逐段明细与 ``ignav_id``
保留在 ``raw``（证据 payload，不进前端）。价格复用（≤30 分钟）反映在供应商
``observed_at``，存入 ``raw``，我们自己的观测时间仍用注入时钟。
"""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

import httpx

from app.adapters.base import AdapterError, envelope, live_clock
from app.adapters.live.cities import resolve_city_iata
from app.agent.state import Transport
from app.config import settings

MAX_PER_CATEGORY = 3


def _amount(value) -> str:
    """把供应商金额（数字或字符串）规范成两位小数字符串（Decimal，ROUND_HALF_UP）。"""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def resolve_airport(code: str) -> str:
    return resolve_city_iata(code)


class IgnavAdapter:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        client: httpx.Client | None = None,
        clock=None,
    ):
        self.api_key = api_key or settings.ignav_api_key
        self.base_url = (base_url or settings.ignav_base_url).rstrip("/")
        self.clock = clock or live_clock
        self._client = client or httpx.Client(
            base_url=self.base_url, timeout=settings.live_timeout_seconds
        )

    def close(self) -> None:
        self._client.close()

    def _post(self, path: str, body: dict) -> dict:
        try:
            resp = self._client.post(path, json=body, headers={"X-Api-Key": self.api_key})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise AdapterError(f"Ignav request failed: {exc}") from exc
        try:
            return resp.json()
        except ValueError as exc:
            raise AdapterError("Ignav returned non-JSON response.") from exc

    def search_one_way(
        self,
        origin: str,
        destination: str,
        departure_date: str,
        cabin_class: str = "economy",
        max_stops: int | None = None,
        market: str | None = None,
        limit: int = MAX_PER_CATEGORY,
    ) -> list[Transport]:
        body: dict = {
            "origin": resolve_airport(origin),
            "destination": resolve_airport(destination),
            "departure_date": departure_date,
            "cabin_class": cabin_class,
        }
        if max_stops is not None:
            body["max_stops"] = max_stops
        if market:
            body["market"] = market
        return self._to_transports(self._post("/fares/one-way", body), limit=limit)

    def search_round_trip(
        self,
        origin: str,
        destination: str,
        departure_date: str,
        return_date: str,
        cabin_class: str = "economy",
        market: str | None = None,
        limit: int = MAX_PER_CATEGORY,
    ) -> list[Transport]:
        data = self.round_trip_data(origin, destination, departure_date, return_date, cabin_class, market)
        return self._to_transports(data, limit=limit)

    def round_trip_data(
        self, origin: str, destination: str, departure_date: str, return_date: str,
        cabin_class: str = "economy", market: str | None = None,
    ) -> dict:
        """Keep segments and paired fares intact for Flight Chat before summary conversion."""
        body: dict = {
            "origin": resolve_airport(origin),
            "destination": resolve_airport(destination),
            "departure_date": departure_date,
            "return_date": return_date,
            "cabin_class": cabin_class,
        }
        if market:
            body["market"] = market
        return self._post("/fares/round-trip", body)

    def booking_link(self, ignav_id: str) -> str | None:
        """用 ``ignav_id`` 取首个购票跳转链接；无可用链接返回 None（不抛）。"""
        try:
            data = self._post("/fares/booking-links", {"ignav_id": ignav_id})
        except AdapterError:
            return None
        for option in data.get("booking_options", []):
            for link in option.get("links", []):
                if link.get("url"):
                    return link["url"]
        return None

    def _to_transports(self, data: dict, limit: int = MAX_PER_CATEGORY) -> list[Transport]:
        observed = self.clock()
        provider_observed_at = data.get("observed_at")
        result: list[Transport] = []
        for itinerary in data.get("itineraries", [])[:limit]:
            result.append(self._transport(itinerary, observed, provider_observed_at))
        return result

    def _transport(
        self, itinerary: dict, observed: datetime, provider_observed_at: str | None
    ) -> Transport:
        price = itinerary.get("price") or {}
        outbound = itinerary.get("outbound") or {}
        segments = outbound.get("segments") or []
        if not segments:
            raise AdapterError("Ignav itinerary has no segments.")
        first, last = segments[0], segments[-1]
        currency = price.get("currency")
        if not currency:
            raise AdapterError("Ignav itinerary is missing price currency.")

        stops = max(0, len(segments) - 1)
        duration = outbound.get("duration_minutes") or sum(
            int(s.get("duration_minutes") or 0) for s in segments
        )
        airline = (
            first.get("operating_carrier_name")
            or outbound.get("carrier")
            or first.get("marketing_carrier_code")
        )
        flight_number = first.get("flight_number") if stops == 0 else None
        source_id = itinerary.get("ignav_id") or f"IGNAV-{flight_number or '?'}"

        # Optional inbound leg (round-trip)
        inbound = itinerary.get("inbound") or {}
        in_segments = inbound.get("segments") or []
        ret_depart = ret_arrive = ret_flight = ret_dep_ap = ret_arr_ap = None
        ret_duration = ret_stops = None
        if in_segments:
            in_first, in_last = in_segments[0], in_segments[-1]
            ret_stops = max(0, len(in_segments) - 1)
            ret_duration = inbound.get("duration_minutes") or sum(
                int(s.get("duration_minutes") or 0) for s in in_segments
            )
            ret_depart = in_first.get("departure_time_utc")
            ret_arrive = in_last.get("arrival_time_utc")
            ret_dep_ap = in_first.get("departure_airport")
            ret_arr_ap = in_last.get("arrival_airport")
            ret_flight = in_first.get("flight_number") if ret_stops == 0 else None

        meta = envelope(source_id, "transport", observed, mode="LIVE")
        raw = {
            "ignav_id": itinerary.get("ignav_id"),
            "airline": airline,
            "flight_number": flight_number,
            "departure_airport": first.get("departure_airport"),
            "arrival_airport": last.get("arrival_airport"),
            "departure_time_utc": first.get("departure_time_utc"),
            "arrival_time_utc": last.get("arrival_time_utc"),
            "duration_minutes": duration,
            "stops": stops,
            "cabin_class": itinerary.get("cabin_class"),
            "round_trip": bool(in_segments),
            "amount": price.get("amount"),
            "currency": currency,
            "provider_observed_at": provider_observed_at,
        }
        if in_segments:
            raw.update({
                "return_flight_number": ret_flight,
                "return_departure_airport": ret_dep_ap,
                "return_arrival_airport": ret_arr_ap,
                "return_departure_time_utc": ret_depart,
                "return_arrival_time_utc": ret_arrive,
                "return_duration_minutes": ret_duration,
                "return_stops": ret_stops,
            })
        return Transport.model_validate(
            {
                **meta,
                "price": _amount(price["amount"]) if price.get("amount") is not None else None,
                "currency": currency,
                "depart_utc": first.get("departure_time_utc"),
                "arrive_utc": last.get("arrival_time_utc"),
                "airline": airline,
                "flight_number": flight_number,
                "depart_airport": first.get("departure_airport"),
                "arrive_airport": last.get("arrival_airport"),
                "duration_minutes": duration,
                "stops": stops,
                "cabin_class": itinerary.get("cabin_class"),
                "return_depart_utc": ret_depart,
                "return_arrive_utc": ret_arrive,
                "return_flight_number": ret_flight,
                "return_depart_airport": ret_dep_ap,
                "return_arrive_airport": ret_arr_ap,
                "return_duration_minutes": ret_duration,
                "return_stops": ret_stops,
                "raw": raw,
            }
        )


__all__ = ["IgnavAdapter", "resolve_airport"]
