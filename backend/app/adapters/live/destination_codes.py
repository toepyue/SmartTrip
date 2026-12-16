"""Hotelbeds 目的地码映射（Atlas Destination Code，P1）。

Hotelbeds 的 availability 搜索使用其自有的 Atlas 目的地码（非 IATA 机场码，但
常与机场码相同，如东京=NRT、上海=PVG）。本模块把城市名（英文/中文/繁体/大小写
不敏感）解析为 Atlas code。

数据来源是 Hotel Content API，抓取后缓存在本地 JSON
（``fixtures/hotelbeds_destinations.json``），在线搜索只读缓存、**不调用 Content API**。

维护：新增/刷新城市时手动运行 ``refresh_destination_cache()``（不带参数抓取全球
所有目的地，分页；也可传 ``country_codes`` 只抓指定国家）。注意测试环境有每日配额。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import httpx

from app.adapters.base import AdapterError
from app.adapters.live.cities import resolve_city_atlas
from app.config import settings

_CACHE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "hotelbeds_destinations.json"
_CONTENT_BASE = "https://api.test.hotelbeds.com"

# 中文/繁体 → 英文名（Content API 默认只返回英文名，故补一层别名）。
_CITY_ALIASES = {
    "东京": "tokyo",
    "東京": "tokyo",
    "上海": "shanghai",
    "北京": "beijing",
    "大阪": "osaka",
    "京都": "kyoto",
    "伦敦": "london",
    "倫敦": "london",
    "纽约": "new york",
    "紐約": "new york",
    "新加坡": "singapore",
    "巴黎": "paris",
    "首尔": "seoul",
    "首爾": "seoul",
    "曼谷": "bangkok",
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
    """城市名或机场/Atlas 代码 → Hotelbeds Atlas destination code；未知城市返回 None。"""
    key = city.strip().casefold()
    if not key:
        return None
    key = _CITY_ALIASES.get(key, key)
    cache = _load_cache()
    record = cache.get(key)
    if record and record.get("code"):
        return record["code"]
    # 支持直接输入缓存中已有的 Atlas 代码（如 LON、NRT、NYC）
    upper = key.upper()
    for rec in cache.values():
        if str(rec.get("code", "")).upper() == upper:
            return rec["code"]
    # 回退到统一城市标准库（支持全球 60+ 热门城市、常见英文别名与 IATA/Atlas 码）
    return resolve_city_atlas(city)


def _fetch(country: str | None, page_size: int, headers: dict) -> dict[str, dict]:
    """分页抓取指定国家（None=全球）的目的地，返回 {英文名小写: 记录}。"""
    results: dict[str, dict] = {}
    offset = 1
    while True:
        params: dict = {
            "fields": "all",
            "language": "ENG",
            "from": offset,
            "to": offset + page_size - 1,
            "useSecondaryLanguage": "false",
        }
        if country:
            params["countryCodes"] = country
        resp = httpx.get(
            f"{_CONTENT_BASE}/hotel-content-api/1.0/locations/destinations",
            params=params,
            headers=headers,
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise AdapterError(f"Hotelbeds Content API error: {data['error']}")

        records = data.get("destinations", [])
        for record in records:
            name = _name_of(record)
            if name:
                results[name.casefold()] = {
                    "code": record.get("code"),
                    "name": name,
                    "countryCode": record.get("countryCode"),
                }

        total = int(data.get("total") or 0)
        if not records or offset + page_size - 1 >= total:
            break
        offset += page_size
    return results


def refresh_destination_cache(
    country_codes: tuple[str, ...] | None = None, page_size: int = 1000
) -> dict:
    """抓取 Content API 目的地并写入本地缓存（维护用，不参与在线搜索）。

    ``country_codes=None`` 时抓取全球所有目的地（分页，约 7436 个）；否则只抓指定
    国家。测试环境有每日配额，全量抓取约需 8 页请求。
    """
    timestamp = int(time.time())
    signature = hashlib.sha256(
        f"{settings.hotelbeds_api_key}{settings.hotelbeds_api_secret}{timestamp}".encode()
    ).hexdigest()
    headers = {
        "Accept": "application/json",
        "Api-key": settings.hotelbeds_api_key,
        "X-Signature": signature,
    }

    destinations: dict[str, dict] = {}
    if country_codes:
        for country in country_codes:
            destinations.update(_fetch(country, page_size, headers))
    else:
        destinations.update(_fetch(None, page_size, headers))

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
