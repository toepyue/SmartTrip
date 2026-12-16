"""Free open-source route duration estimator (OSM Nominatim + OSRM) with city-baseline fallback.

Used in LIVE mode when fixed events exist so BR-03 transfer checks always have auditable
route evidence instead of failing with INCOMPLETE_EVIDENCE:
1. Try geocoding the event location via OSM Nominatim + driving route via OSRM.
2. If geocoding/routing fails, times out, or location is generic/empty, fall back to the
   destination city's standard airport-to-center transfer baseline (cities.py), explicitly
   recording the estimation method in ``Route.raw`` so it surfaces in Assumptions & Evidence.
"""
from __future__ import annotations

import logging
import math
from typing import Any

import httpx

from app.adapters.base import envelope, live_clock
from app.adapters.live.cities import lookup_city
from app.agent.state import Route
from app.config import settings

logger = logging.getLogger(__name__)

DEFAULT_FALLBACK_TRANSFER_MIN = 45
DEFAULT_INTRA_CITY_MIN = 25
MIN_AIRPORT_TRANSFER_MIN = 20
# Extra airport deplane/customs/baggage margin added on top of raw road driving time (minutes).
AIRPORT_EXIT_OVERHEAD_MIN = 20


class LiveRouteAdapter:
    def __init__(
        self,
        nominatim_base_url: str | None = None,
        osrm_base_url: str | None = None,
        nominatim_client: httpx.Client | None = None,
        osrm_client: httpx.Client | None = None,
        clock=None,
    ):
        self.nominatim_base_url = (nominatim_base_url or settings.nominatim_base_url).rstrip("/")
        self.osrm_base_url = (osrm_base_url or settings.osrm_base_url).rstrip("/")
        self.clock = clock or live_clock
        self._owns_nom = nominatim_client is None
        self._owns_osrm = osrm_client is None
        self._nom = nominatim_client or httpx.Client(
            base_url=self.nominatim_base_url,
            timeout=settings.route_timeout_seconds,
            headers={"User-Agent": "SmartTrip/0.1 (academic travel planner)"},
        )
        self._osrm = osrm_client or httpx.Client(
            base_url=self.osrm_base_url,
            timeout=settings.route_timeout_seconds,
        )
        self._geo_cache: dict[str, tuple[float, float] | None] = {}

    def close(self) -> None:
        if self._owns_nom:
            self._nom.close()
        if self._owns_osrm:
            self._osrm.close()

    def _geocode(self, place: str, city_name: str) -> tuple[float, float] | None:
        query = f"{place}, {city_name}" if city_name and city_name.casefold() not in place.casefold() else place
        key = query.strip().casefold()
        if key in self._geo_cache:
            return self._geo_cache[key]
        try:
            resp = self._nom.get("/search", params={"q": query, "format": "json", "limit": 1})
            resp.raise_for_status()
            rows = resp.json()
            if isinstance(rows, list) and rows:
                coords = (float(rows[0]["lat"]), float(rows[0]["lon"]))
                self._geo_cache[key] = coords
                return coords
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.debug("Nominatim geocode failed for %r: %s", query, exc)
        self._geo_cache[key] = None
        return None

    def _osrm_driving_minutes(
        self, start: tuple[float, float], end: tuple[float, float]
    ) -> int | None:
        # OSRM expects lon,lat order.
        path = f"/route/v1/driving/{start[1]},{start[0]};{end[1]},{end[0]}"
        try:
            resp = self._osrm.get(path, params={"overview": "false"})
            resp.raise_for_status()
            data = resp.json()
            routes = data.get("routes") or []
            if routes and routes[0].get("duration") is not None:
                return max(5, int(math.ceil(float(routes[0]["duration"]) / 60.0)))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.debug("OSRM route failed: %s", exc)
        return None

    def estimate_airport_to_location(
        self,
        destination: str,
        target_location: str | None,
        source_id: str = "R-EST-AIRPORT",
    ) -> Route:
        """Estimate Airport -> target_location duration (OSRM first, city baseline fallback)."""
        observed = self.clock()
        city = lookup_city(destination)
        city_name = city.canonical if city else destination.strip()
        target_label = (target_location or "").strip() or f"{city_name} center"

        duration_min: int | None = None
        method = "city_airport_baseline"
        raw_extra: dict[str, Any] = {}

        if city is not None:
            dest_coords: tuple[float, float] | None = None
            if target_location and target_location.strip().casefold() != city_name.casefold():
                dest_coords = self._geocode(target_location.strip(), city_name)
            if dest_coords is None:
                dest_coords = city.center_coords
            road_min = self._osrm_driving_minutes(city.airport_coords, dest_coords)
            if road_min is not None:
                duration_min = max(MIN_AIRPORT_TRANSFER_MIN, road_min + AIRPORT_EXIT_OVERHEAD_MIN)
                method = "osrm_estimate"
                raw_extra["road_minutes"] = road_min
                raw_extra["airport_exit_minutes"] = AIRPORT_EXIT_OVERHEAD_MIN
            else:
                duration_min = city.airport_transfer_min
        else:
            duration_min = DEFAULT_FALLBACK_TRANSFER_MIN

        meta = envelope(source_id, "route", observed, mode="LIVE")
        raw = {
            "from": "Airport",
            "to": target_label,
            "duration_min": duration_min,
            "method": method,
            "estimated": True,
            **raw_extra,
        }
        return Route.model_validate({**meta, "from": "Airport", "to": target_label, "duration_min": duration_min, "raw": raw})

    def estimate_point_to_point(
        self,
        destination: str,
        from_location: str | None,
        to_location: str | None,
        source_id: str,
    ) -> Route:
        """Estimate intra-city transfer duration between two fixed event locations."""
        observed = self.clock()
        city = lookup_city(destination)
        city_name = city.canonical if city else destination.strip()
        frm = (from_location or "").strip() or f"{city_name} center"
        to = (to_location or "").strip() or f"{city_name} center"

        duration_min = DEFAULT_INTRA_CITY_MIN
        method = "city_intra_baseline"
        if frm.casefold() == to.casefold():
            duration_min = 0
            method = "same_location"
        else:
            c1 = self._geocode(frm, city_name)
            c2 = self._geocode(to, city_name)
            if c1 is not None and c2 is not None:
                road_min = self._osrm_driving_minutes(c1, c2)
                if road_min is not None:
                    duration_min = road_min
                    method = "osrm_estimate"

        meta = envelope(source_id, "route", observed, mode="LIVE")
        raw = {
            "from": frm,
            "to": to,
            "duration_min": duration_min,
            "method": method,
            "estimated": method != "same_location",
        }
        return Route.model_validate({**meta, "from": frm, "to": to, "duration_min": duration_min, "raw": raw})


__all__ = ["LiveRouteAdapter"]
