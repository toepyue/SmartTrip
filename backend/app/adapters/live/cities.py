"""Unified city directory for LIVE adapters, timezone inference, and airport transfer baselines.

Bridges Ignav (IATA airport/city codes), Hotelbeds (Atlas destination codes),
IANA timezones, and default airport-to-city-center coordinates / transfer times.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CityInfo:
    canonical: str
    iata: str
    atlas: str
    timezone: str
    airport_transfer_min: int
    airport_coords: tuple[float, float]  # (lat, lon)
    center_coords: tuple[float, float]   # (lat, lon)
    aliases: tuple[str, ...] = ()


# Global business & leisure hub catalog.
# Atlas codes follow Hotelbeds Content API conventions (verified cache entries take precedence
# when present in fixtures/hotelbeds_destinations.json).
CITIES: tuple[CityInfo, ...] = (
    # East Asia
    CityInfo("Tokyo", "TYO", "NRT", "Asia/Tokyo", 60, (35.7720, 140.3929), (35.6812, 139.7671), ("nrt", "hnd", "narita", "haneda", "东京", "東京")),
    CityInfo("Osaka", "OSA", "ITM", "Asia/Tokyo", 50, (34.4347, 135.2441), (34.6937, 135.5023), ("kix", "itm", "kansai", "大阪")),
    CityInfo("Kyoto", "KIX", "KIX", "Asia/Tokyo", 75, (34.4347, 135.2441), (35.0116, 135.7681), ("京都",)),
    CityInfo("Sapporo", "CTS", "CTS", "Asia/Tokyo", 45, (42.7752, 141.6923), (43.0618, 141.3545), ("spk",)),
    CityInfo("Fukuoka", "FUK", "FUK", "Asia/Tokyo", 20, (33.5859, 130.4507), (33.5902, 130.4017), ()),
    CityInfo("Shanghai", "PVG", "PVG", "Asia/Shanghai", 50, (31.1443, 121.8083), (31.2304, 121.4737), ("sha", "pudong", "hongqiao", "上海")),
    CityInfo("Beijing", "PEK", "PEK", "Asia/Shanghai", 50, (40.0799, 116.6031), (39.9042, 116.4074), ("pkx", "bjs", "北京")),
    CityInfo("Guangzhou", "CAN", "CAN", "Asia/Shanghai", 45, (23.3924, 113.2988), (23.1291, 113.2644), ()),
    CityInfo("Shenzhen", "SZX", "SZX", "Asia/Shanghai", 45, (22.6393, 113.8107), (22.5431, 114.0579), ()),
    CityInfo("Chengdu", "CTU", "CTU", "Asia/Shanghai", 50, (30.5785, 103.9471), (30.5728, 104.0668), ("tfu",)),
    CityInfo("Hangzhou", "HGH", "HGH", "Asia/Shanghai", 45, (30.2295, 120.4345), (30.2741, 120.1551), ()),
    CityInfo("Hong Kong", "HKG", "HKG", "Asia/Hong_Kong", 35, (22.3080, 113.9185), (22.2855, 114.1577), ("hongkong", "hk")),
    CityInfo("Taipei", "TPE", "TPE", "Asia/Taipei", 45, (25.0797, 121.2342), (25.0330, 121.5654), ("tsa",)),
    CityInfo("Seoul", "SEL", "ICN", "Asia/Seoul", 55, (37.4602, 126.4407), (37.5665, 126.9780), ("icn", "gmp", "incheon", "首尔", "首爾")),
    CityInfo("Busan", "PUS", "PUS", "Asia/Seoul", 35, (35.1795, 128.9382), (35.1796, 129.0756), ()),
    # Southeast & South Asia
    CityInfo("Singapore", "SIN", "SIN", "Asia/Singapore", 30, (1.3644, 103.9915), (1.2897, 103.8501), ("changi", "sg", "新加坡")),
    CityInfo("Bangkok", "BKK", "BKK", "Asia/Bangkok", 45, (13.6900, 100.7501), (13.7563, 100.5018), ("dmk", "曼谷")),
    CityInfo("Kuala Lumpur", "KUL", "KUL", "Asia/Kuala_Lumpur", 45, (2.7456, 101.7072), (3.1390, 101.6869), ("kl",)),
    CityInfo("Ho Chi Minh City", "SGN", "SGN", "Asia/Ho_Chi_Minh", 35, (10.8188, 106.6519), (10.7769, 106.7009), ("saigon", "hcmc")),
    CityInfo("Hanoi", "HAN", "HAN", "Asia/Ho_Chi_Minh", 40, (21.2212, 105.8072), (21.0285, 105.8542), ()),
    CityInfo("Manila", "MNL", "MNL", "Asia/Manila", 45, (14.5086, 121.0194), (14.5995, 120.9842), ()),
    CityInfo("Jakarta", "CGK", "JKT", "Asia/Jakarta", 55, (-6.1256, 106.6559), (-6.2088, 106.8456), ("jkt",)),
    CityInfo("Bali", "DPS", "DPS", "Asia/Makassar", 45, (-8.7482, 115.1672), (-8.6500, 115.2167), ("denpasar",)),
    CityInfo("Mumbai", "BOM", "BOM", "Asia/Kolkata", 45, (19.0896, 72.8656), (19.0760, 72.8777), ()),
    CityInfo("Delhi", "DEL", "DEL", "Asia/Kolkata", 40, (28.5562, 77.1000), (28.6139, 77.2090), ("new delhi",)),
    CityInfo("Bengaluru", "BLR", "BLR", "Asia/Kolkata", 60, (13.1986, 77.7066), (12.9716, 77.5946), ("bangalore",)),
    # Middle East
    CityInfo("Dubai", "DXB", "DXB", "Asia/Dubai", 30, (25.2532, 55.3657), (25.2048, 55.2708), ()),
    CityInfo("Abu Dhabi", "AUH", "AUH", "Asia/Dubai", 35, (24.4330, 54.6511), (24.4539, 54.3773), ()),
    CityInfo("Doha", "DOH", "DOH", "Asia/Qatar", 25, (25.2731, 51.6081), (25.2854, 51.5310), ()),
    CityInfo("Istanbul", "IST", "IST", "Europe/Istanbul", 50, (41.2753, 28.7519), (41.0082, 28.9784), ("saw",)),
    # Europe
    CityInfo("London", "LON", "LON", "Europe/London", 50, (51.4700, -0.4543), (51.5074, -0.1278), ("lhr", "lgw", "lcy", "stn", "heathrow", "gatwick", "伦敦", "倫敦")),
    CityInfo("Paris", "PAR", "PAR", "Europe/Paris", 50, (49.0097, 2.5479), (48.8566, 2.3522), ("cdg", "ory", "巴黎")),
    CityInfo("Frankfurt", "FRA", "FRA", "Europe/Berlin", 25, (50.0379, 8.5622), (50.1109, 8.6821), ()),
    CityInfo("Berlin", "BER", "BER", "Europe/Berlin", 40, (52.3667, 13.5033), (52.5200, 13.4050), ()),
    CityInfo("Munich", "MUC", "MUC", "Europe/Berlin", 45, (48.3537, 11.7750), (48.1351, 11.5820), ()),
    CityInfo("Amsterdam", "AMS", "AMS", "Europe/Amsterdam", 25, (52.3105, 4.7683), (52.3676, 4.9041), ("schiphol",)),
    CityInfo("Zurich", "ZRH", "ZRH", "Europe/Zurich", 20, (47.4582, 8.5555), (47.3769, 8.5417), ()),
    CityInfo("Geneva", "GVA", "GVA", "Europe/Zurich", 20, (46.2381, 6.1089), (46.2044, 6.1432), ()),
    CityInfo("Madrid", "MAD", "MAD", "Europe/Madrid", 30, (40.4983, -3.5676), (40.4168, -3.7038), ()),
    CityInfo("Barcelona", "BCN", "BCN", "Europe/Madrid", 30, (41.2974, 2.0833), (41.3851, 2.1734), ()),
    CityInfo("Rome", "ROM", "ROM", "Europe/Rome", 45, (41.8003, 12.2389), (41.9028, 12.4964), ("fco", "cia")),
    CityInfo("Milan", "MIL", "MIL", "Europe/Milan", 50, (45.6301, 8.7255), (45.4642, 9.1900), ("mxp", "lin")),
    CityInfo("Vienna", "VIE", "VIE", "Europe/Vienna", 25, (48.1103, 16.5697), (48.2082, 16.3738), ()),
    CityInfo("Brussels", "BRU", "BRU", "Europe/Brussels", 25, (50.9010, 4.4844), (50.8503, 4.3517), ()),
    CityInfo("Dublin", "DUB", "DUB", "Europe/Dublin", 30, (53.4264, -6.2499), (53.3498, -6.2603), ()),
    CityInfo("Edinburgh", "EDI", "EDI", "Europe/London", 30, (55.9508, -3.3615), (55.9533, -3.1883), ()),
    CityInfo("Manchester", "MAN", "MAN", "Europe/London", 30, (53.3537, -2.2750), (53.4808, -2.2426), ()),
    CityInfo("Stockholm", "STO", "STO", "Europe/Stockholm", 40, (59.6519, 17.9186), (59.3293, 18.0686), ("arn",)),
    CityInfo("Copenhagen", "CPH", "CPH", "Europe/Copenhagen", 20, (55.6180, 12.6508), (55.6761, 12.5683), ()),
    CityInfo("Lisbon", "LIS", "LIS", "Europe/Lisbon", 25, (38.7756, -9.1354), (38.7223, -9.1393), ()),
    CityInfo("Athens", "ATH", "ATH", "Europe/Athens", 40, (37.9364, 23.9445), (37.9838, 23.7275), ()),
    CityInfo("Prague", "PRG", "PRG", "Europe/Prague", 35, (50.1008, 14.2600), (50.0755, 14.4378), ()),
    # North America
    CityInfo("New York", "NYC", "NYC", "America/New_York", 55, (40.6413, -73.7781), (40.7580, -73.9855), ("jfk", "ewr", "lga", "new york city", "manhattan", "纽约", "紐約")),
    CityInfo("San Francisco", "SFO", "SFO", "America/Los_Angeles", 35, (37.6213, -122.3790), (37.7749, -122.4194), ("sf",)),
    CityInfo("Los Angeles", "LAX", "LAX", "America/Los_Angeles", 45, (33.9416, -118.4085), (34.0522, -118.2437), ("la",)),
    CityInfo("Chicago", "CHI", "CHI", "America/Chicago", 45, (41.9742, -87.9073), (41.8781, -87.6298), ("ord", "mdw")),
    CityInfo("Boston", "BOS", "BOS", "America/New_York", 25, (42.3656, -71.0096), (42.3601, -71.0589), ()),
    CityInfo("Seattle", "SEA", "SEA", "America/Los_Angeles", 35, (47.4502, -122.3088), (47.6062, -122.3321), ()),
    CityInfo("Washington", "WAS", "WAS", "America/New_York", 35, (38.8512, -77.0402), (38.9072, -77.0369), ("washington dc", "washington, d.c.", "dca", "iad")),
    CityInfo("Miami", "MIA", "MIA", "America/New_York", 30, (25.7959, -80.2870), (25.7617, -80.1918), ()),
    CityInfo("Toronto", "YTO", "YTO", "America/Toronto", 35, (43.6777, -79.6248), (43.6532, -79.3832), ("yyz",)),
    CityInfo("Vancouver", "YVR", "YVR", "America/Vancouver", 30, (49.1967, -123.1815), (49.2827, -123.1207), ()),
    # Oceania
    CityInfo("Sydney", "SYD", "SYD", "Australia/Sydney", 30, (-33.9399, 151.1753), (-33.8688, 151.2093), ()),
    CityInfo("Melbourne", "MEL", "MEL", "Australia/Melbourne", 35, (-37.6690, 144.8410), (-37.8136, 144.9631), ()),
    CityInfo("Auckland", "AKL", "AKL", "Pacific/Auckland", 35, (-37.0082, 174.7850), (-36.8485, 174.7633), ()),
)


def _build_index() -> dict[str, CityInfo]:
    index: dict[str, CityInfo] = {}
    for city in CITIES:
        keys = (city.canonical, city.iata, city.atlas, *city.aliases)
        for key in keys:
            norm = key.strip().casefold()
            if norm and norm not in index:
                index[norm] = city
    return index


_CITY_INDEX: dict[str, CityInfo] = _build_index()


def lookup_city(query: str) -> CityInfo | None:
    """Resolve a city name, IATA airport/city code, or Atlas code to a CityInfo record."""
    if not query:
        return None
    norm = query.strip().casefold()
    if not norm:
        return None
    direct = _CITY_INDEX.get(norm)
    if direct is not None:
        return direct
    # Strip trailing ", Country" / ", State" (e.g. "London, UK" -> "London")
    if "," in norm:
        head = norm.split(",", 1)[0].strip()
        if head in _CITY_INDEX:
            return _CITY_INDEX[head]
    return None


def infer_timezone(destination: str) -> str | None:
    """Return the default IANA timezone for a known destination city or code."""
    city = lookup_city(destination)
    return city.timezone if city is not None else None


def resolve_city_iata(query: str) -> str:
    """Resolve a city name or airport code to an uppercase IATA code for Ignav."""
    cleaned = query.strip()
    if not cleaned:
        return ""
    # If the user already typed a 3-letter IATA airport code (e.g. LHR, NRT, PVG),
    # keep specific airport codes as-is while still normalizing known city names.
    if len(cleaned) == 3 and cleaned.isalpha() and cleaned.isupper():
        return cleaned
    city = lookup_city(cleaned)
    if city is not None:
        return city.iata
    return cleaned.upper()


def resolve_city_atlas(query: str) -> str | None:
    """Resolve a city name or code to its Hotelbeds Atlas destination code."""
    city = lookup_city(query)
    return city.atlas if city is not None else None


__all__ = [
    "CityInfo",
    "CITIES",
    "lookup_city",
    "infer_timezone",
    "resolve_city_iata",
    "resolve_city_atlas",
]
