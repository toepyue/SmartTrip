"""Hotelbeds 目的地码映射（Atlas Destination Code，P1）。

Hotelbeds 的 availability 搜索使用其自有的 Atlas 目的地码（非 IATA / 城市名）。
本模块把城市名（英文/中文/大小写不敏感）解析为 Atlas code。数据来源是
Hotel Content API，抓取后缓存在本地 JSON（``fixtures/hotelbeds_destinations.json``），
在线搜索只读缓存、不调用 Content API。

维护方式：新增城市时运行 ``refresh_destination_cache()`` 重新抓取并覆盖缓存。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import httpx

from app.config import settings

_CACHE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "hotelbeds_destinations.json"
_CONTENT_BASE = "https://api.test.hotelbeds.com"

# 中文/繁体 → 英文名（Content API 仅返回英文名，故补一层别名）。
_CITY_ALIASES = {
    "东京": "tokyo",
    "東京": "tokyo",
}


def _name_of(record: dict) -> str:
    name = record.get("name", "")
    return name.get("content", "") if isinstance(name, dict) else str(name)


def _load_cache() -> dict[str, dict]:
    try:
        data = json.loads(_CACHE_PATH.read_text(encoding="utf-8"))
        return data.get("destinations", {})
    except (OSError, KeyError, json.JSONDecodeError):
        return {}


def resolve_destination_code(city: str) -> str | None:
    """城市名 → Hotelbeds Atlas destination code；未知城市返回 None。"""
    key = city.strip().casefold()
    key = _CITY_ALIASES.get(key, key)
    record = _load_cache().get(key)
    return record.get("code") if record else None


def refresh_destination_cache(country_codes: tuple[str, ...] = ("JP",)) -> dict:
    """抓取 Content API 的目的地列表并写入本地缓存（维护用，不参与在线搜索）。"""
    timestamp = int(time.time())
    signature = hashlib.sha256(
        f"{settings.hotelbeds_api_key}{settings.hotelbeds_api_secret}{timestamp}".encode()
    ).hexdigest()

    destinations: dict[str, dict] = {}
    for country in country_codes:
        resp = httpx.get(
            f"{_CONTENT_BASE}/hotel-content-api/1.0/locations/destinations",
            params={
                "fields": "all",
                "language": "ENG",
                "countryCodes": country,
                "from": 1,
                "to": 100,
                "useSecondaryLanguage": "false",
            },
            headers={
                "Accept": "application/json",
                "Api-key": settings.hotelbeds_api_key,
                "X-Signature": signature,
            },
            timeout=30,
        )
        resp.raise_for_status()
        for record in resp.json().get("destinations", []):
            name = _name_of(record)
            if not name:
                continue
            destinations[name.casefold()] = {
                "code": record.get("code"),
                "name": name,
                "countryCode": record.get("countryCode"),
            }

    _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _CACHE_PATH.write_text(
        json.dumps(
            {"destinations": destinations, "fetched_at": time.strftime("%Y-%m-%d")},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return destinations


__all__ = ["resolve_destination_code", "refresh_destination_cache"]
