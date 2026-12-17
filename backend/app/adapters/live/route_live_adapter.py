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
        self._geo_label_cache: dict[str, str | None] = {}

    def close(self) -> None:
        if self._owns_nom:
            self._nom.close()
        if self._owns_osrm:
            self._osrm.close()

    @staticmethod
    def _haversine_km(start: tuple[float, float], end: tuple[float, float]) -> float:
        r = 6371.0
        lat1, lon1 = math.radians(start[0]), math.radians(start[1])
        lat2, lon2 = math.radians(end[0]), math.radians(end[1])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        return 2 * r * math.asin(math.sqrt(min(1.0, a)))

    @staticmethod
    def _public_area_label(display_name: str | None) -> str | None:
        """Extract a short public landmark/neighborhood label from Nominatim display_name."""
        if not display_name:
            return None
        parts = [p.strip() for p in display_name.split(",") if p.strip()]
        # Drop pure street numbers so no house number leaks into public labels.
        filtered = [p for p in parts if not p.isdigit()]
        return ", ".join(filtered[:3]) if filtered else None

    def geocode_place(self, place: str, city_name: str) -> tuple[float, float, str | None] | None:
        """Geocode a place in a city, returning (lat, lon, public_area_label)."""
        coords = self._geocode(place, city_name)
        if coords is None:
            return None
        query = f"{place}, {city_name}" if city_name and city_name.casefold() not in place.casefold() else place
        label = self._geo_label_cache.get(query.strip().casefold())
        return (coords[0], coords[1], label)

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
                self._geo_label_cache[key] = self._public_area_label(rows[0].get("display_name"))
                return coords
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.debug("Nominatim geocode failed for %r: %s", query, exc)
        self._geo_cache[key] = None
        self._geo_label_cache[key] = None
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

    def estimate_airport_to_hotel(
        self,
        destination: str,
        hotel_name: str | None,
        hotel_coords: tuple[float, float] | None = None,
        source_id: str = "R-EST-AIRPORT-HOTEL",
    ) -> Route:
        """Estimate Airport -> Hotel transfer duration for arrival day."""
        observed = self.clock()
        city = lookup_city(destination)
        city_name = city.canonical if city else destination.strip()
        target_label = f"{hotel_name.strip()} (Hotel)" if hotel_name and hotel_name.strip() else f"{city_name} Hotel"

        duration_min: int
        method = "city_airport_baseline"
        raw_extra: dict[str, Any] = {}

        if city is not None:
            dest_coords = hotel_coords
            if dest_coords is None and hotel_name and hotel_name.strip():
                dest_coords = self._geocode(hotel_name.strip(), city_name)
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
            "transit_mode": "airport_transfer",
            "method": method,
            "estimated": True,
            **raw_extra,
        }
        return Route.model_validate({**meta, "from": "Airport", "to": target_label, "duration_min": duration_min, "raw": raw})

    def estimate_hotel_to_location(
        self,
        destination: str,
        hotel_name: str | None,
        target_location: str | None,
        *,
        hotel_coords: tuple[float, float] | None = None,
        target_coords: tuple[float, float] | None = None,
        preferred_mode: str = "subway",
        source_id: str = "R-EST-HOTEL-1",
    ) -> Route:
        """Estimate Hotel -> Venue/Attraction commute with real hotel origin and transit mode."""
        observed = self.clock()
        city = lookup_city(destination)
        city_name = city.canonical if city else destination.strip()
        hotel_label = f"{hotel_name.strip()} (Hotel)" if hotel_name and hotel_name.strip() else f"{city_name} Hotel"
        target_label = (target_location or "").strip() or f"{city_name} center"

        c_hotel = hotel_coords
        if c_hotel is None and hotel_name and hotel_name.strip():
            c_hotel = self._geocode(hotel_name.strip(), city_name)
        if c_hotel is None and city is not None:
            c_hotel = city.center_coords

        c_target = target_coords
        if c_target is None and target_location and target_location.strip():
            c_target = self._geocode(target_location.strip(), city_name)

        duration_min = DEFAULT_INTRA_CITY_MIN
        actual_mode = preferred_mode if preferred_mode in {"subway", "walking", "driving"} else "subway"
        method = "city_intra_baseline"
        raw_extra: dict[str, Any] = {}

        if c_hotel is not None and c_target is not None:
            dist_km = self._haversine_km(c_hotel, c_target)
            raw_extra["distance_km"] = round(dist_km, 1)
            # Walking time baseline (~4.5 km/h with street detour factor 1.25x)
            walk_min = max(5, int(math.ceil((dist_km * 1.25) / 4.5 * 60)))
            raw_extra["walk_minutes"] = walk_min
            road_min = self._osrm_driving_minutes(c_hotel, c_target)
            if road_min is not None:
                raw_extra["road_minutes"] = road_min

            if dist_km < 0.2:
                duration_min = 5
                actual_mode = "walking"
                method = "osm_walk_estimate"
            elif dist_km < 1.1 and preferred_mode != "driving":
                duration_min = walk_min
                actual_mode = "walking"
                method = "osm_walk_estimate"
            elif actual_mode == "subway":
                # Estimate metro ride (~22 km/h effective urban speed) + station walk/wait overhead (~14 min).
                est_subway = max(15, int(math.ceil(dist_km * 2.8 + 14)))
                if road_min is not None:
                    # Blend OSRM road duration and urban rail speed for stable, realistic durations.
                    duration_min = max(15, min(95, int(round((est_subway + road_min + 10) / 2.0))))
                    method = "osm_transit_estimate"
                else:
                    duration_min = min(95, est_subway)
                    method = "osm_transit_estimate"
            elif road_min is not None:
                duration_min = road_min
                actual_mode = "driving"
                method = "osrm_estimate"
            else:
                duration_min = max(10, int(math.ceil(dist_km * 3.0 + 8)))
                method = "osm_distance_estimate"

        meta = envelope(source_id, "route", observed, mode="LIVE")
        raw = {
            "from": hotel_label,
            "to": target_label,
            "duration_min": duration_min,
            "transit_mode": actual_mode,
            "method": method,
            "estimated": True,
            **raw_extra,
        }
        return Route.model_validate(
            {**meta, "from": hotel_label, "to": target_label, "duration_min": duration_min, "raw": raw}
        )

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
