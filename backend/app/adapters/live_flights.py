"""Search one-way fares on Google Flights via SerpApi. Local times come from each airport."""
from __future__ import annotations

import json
import os
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import cache
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

import airportsdata

from app.adapters.base import format_utc


class ProviderError(Exception):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.status = code, status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def provider_json(request: Request, provider: str) -> dict:
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            data = json.loads(response.read(4_000_000))
    except HTTPError as exc:
        if exc.code == 429:
            raise ProviderError("PROVIDER_LIMIT", f"{provider} quota or rate limit reached. Try again later.") from None
        if exc.code in (401, 402, 403):
            raise ProviderError("PROVIDER_ACCESS", f"{provider} rejected the server credentials or billing configuration.") from None
        raise ProviderError("PROVIDER_ERROR", f"{provider} could not complete the request.") from None
    except (OSError, URLError, ValueError):
        raise ProviderError("PROVIDER_UNAVAILABLE", f"{provider} did not return a usable response. Try again later.") from None
    if not isinstance(data, dict):
        raise ProviderError("PROVIDER_RESPONSE", f"{provider} returned an unexpected response.")
    return data


@cache
def airports():
    return airportsdata.load("IATA")


def _normalize(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if c.isalnum())


# City-wide searches include the principal airports even when the database lists a suburb.
_CITY_AIRPORTS = {
    "newyork": ("JFK", "LGA", "EWR"), "nyc": ("JFK", "LGA", "EWR"), "纽约": ("JFK", "LGA", "EWR"),
    "shanghai": ("PVG", "SHA"), "上海": ("PVG", "SHA"),
    "beijing": ("PEK", "PKX"), "北京": ("PEK", "PKX"),
    "tokyo": ("HND", "NRT"), "tyo": ("HND", "NRT"), "东京": ("HND", "NRT"),
    "london": ("LHR", "LGW", "STN", "LTN", "LCY", "SEN"), "伦敦": ("LHR", "LGW", "STN", "LTN", "LCY", "SEN"),
    "losangeles": ("LAX",), "洛杉矶": ("LAX",), "旧金山": ("SFO",), "香港": ("HKG",),
}


@cache
def metro_airports():
    result = {}
    for code, metro in airportsdata.load_iata_macs().items():
        for label in (code, metro["name"]):
            result[_normalize(label)] = tuple(metro["airports"])
    return result


def resolve_airports(value: str) -> tuple[str, ...]:
    key = _normalize(value)
    if key in _CITY_AIRPORTS:
        return _CITY_AIRPORTS[key]
    if value.strip().upper() in airports():
        return (value.strip().upper(),)
    if key in metro_airports():
        return metro_airports()[key]
    matches = [a for a in airports().values() if key and key in (_normalize(a["city"]), _normalize(a["name"]))]
    if len({(a["country"], a["subd"]) for a in matches}) == 1 and len(matches) <= 8:
        return tuple(sorted(a["iata"] for a in matches))
    raise ProviderError("UNKNOWN_AIRPORT", f"Choose a specific airport for {value} using its three-letter IATA code.", 422)


@dataclass
class Offer:
    price: Decimal
    segments: list[dict]
    observed_at: datetime
    search_id: str
    currency: str = "CNY"

    @property
    def departure(self) -> str:
        return self.segments[0]["depart_utc"]

    @property
    def arrival(self) -> str:
        return self.segments[-1]["arrive_utc"]


def _airport_time(point: dict) -> tuple[str, str, str]:
    code = point["id"]
    zone = ZoneInfo(airports()[code]["tz"])
    naive = datetime.strptime(point["time"], "%Y-%m-%d %H:%M")
    local = naive.replace(tzinfo=zone)
    # A wall time repeated at DST fall-back has no unambiguous UTC timestamp in this feed.
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("Ambiguous airport time")
    return code, zone.key, format_utc(local)


def _offer(row, origins, destinations, day, observed, search_id):
    price = Decimal(str(row["price"]))
    if not price.is_finite() or price <= 0:
        raise ValueError("Invalid fare")
    segments = []
    for leg in row["flights"]:
        dep, dep_zone, start = _airport_time(leg["departure_airport"])
        arr, arr_zone, end = _airport_time(leg["arrival_airport"])
        if not leg.get("flight_number") or end <= start or (segments and start < segments[-1]["arrive_utc"]):
            raise ValueError("Invalid flight segment")
        segments.append(dict(origin=dep, destination=arr, depart_tz=dep_zone, arrive_tz=arr_zone,
                             depart_utc=start, arrive_utc=end, flight_number=leg["flight_number"], airline=leg["airline"]))
    if (not segments or segments[0]["origin"] not in origins or segments[-1]["destination"] not in destinations
            or row["flights"][0]["departure_airport"]["time"][:10] != day.isoformat()):
        raise ValueError("Mismatched route or departure date")
    return Offer(price, segments, observed, search_id)


def search_fares(origins: tuple[str, ...], destinations: tuple[str, ...], day: date) -> list[Offer]:
    key = os.getenv("SERPAPI_API_KEY", "").strip()
    if not key:
        raise ProviderError("FLIGHTS_NOT_CONFIGURED", "Live flight search is currently unavailable. Please contact the site administrator.")
    query = urlencode(dict(engine="google_flights", type=2, departure_id=",".join(origins),
                           arrival_id=",".join(destinations), outbound_date=day.isoformat(), currency="CNY",
                           adults=1, hl="en", no_cache="true", api_key=key))
    data = provider_json(Request("https://serpapi.com/search.json?" + query), "SerpApi")
    if data.get("error"):
        message = str(data["error"]).casefold()
        if any(s in message for s in ("hasn't returned any results", "no flights", "no results")):
            return []
        raise ProviderError("FLIGHT_SEARCH_FAILED", "The flight provider could not complete this search.")
    meta = data.get("search_metadata")
    if not isinstance(meta, dict) or meta.get("status") != "Success":
        raise ProviderError("FLIGHT_SEARCH_FAILED", "The flight provider did not confirm a successful search.")
    groups = [data.get("best_flights", []), data.get("other_flights", [])]
    if not all(isinstance(group, list) for group in groups):
        raise ProviderError("PROVIDER_RESPONSE", "The flight provider returned malformed flight results.", 502)
    rows = groups[0] + groups[1]
    observed = datetime.now(timezone.utc).replace(microsecond=0)
    offers = []
    for row in rows:
        try:
            offers.append(_offer(row, origins, destinations, day, observed, data["search_metadata"]["id"]))
        except (ValueError, KeyError, TypeError, InvalidOperation):
            continue
    if rows and not offers:
        raise ProviderError("UNVERIFIED_FLIGHTS", "Flight results were returned, but their dates, airports or fares could not be verified.", 502)
    return sorted((o for o in offers if o.departure > format_utc(observed)), key=lambda o: o.price)
