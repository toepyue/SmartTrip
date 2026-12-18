"""Keep through-fares intact when comparing them with the user's constraints."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os
from zoneinfo import ZoneInfo

from app.adapters.base import AdapterError, format_utc, live_clock, parse_utc
from app.adapters.live.cities import lookup_city
from app.adapters.live.fx_live_adapter import LiveFxAdapter
from app.adapters.live.ignav_adapter import IgnavAdapter
from app.adapters.live_flights import Offer, ProviderError, airports
from app.agent.state import Fx


@dataclass
class FlightPair:
    outbound: list[dict]
    inbound: list[dict]
    fares: tuple[Offer, ...]  # one combined fare or two separately priced tickets
    fx: Fx | None = None

    @property
    def total_cny(self) -> Decimal:
        rate = Decimal(self.fx.rate) if self.fx else Decimal(1)
        return sum((fare.price * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                   for fare in self.fares)


def use_ignav() -> bool:
    """Use the existing LIVE configuration without requiring any hotel credentials."""
    return (not os.getenv("SERPAPI_API_KEY", "").strip()
            and os.getenv("SMARTTRIP_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
            and bool(os.getenv("IGNAV_API_KEY", "").strip()))


def _query_code(name: str, codes: tuple[str, ...]) -> str:
    if len(codes) == 1:
        return codes[0]
    city = lookup_city(name)
    return city.iata if city else codes[0]


def _segments(leg, origins, destinations, day):
    result = []
    last_arrival = None
    for part in leg["segments"]:
        origin, destination = part["departure_airport"], part["arrival_airport"]
        zone = ZoneInfo(airports()[origin]["tz"])
        arrival_zone = ZoneInfo(airports()[destination]["tz"])
        departure = parse_utc(part["departure_time_utc"])
        arrival = parse_utc(part["arrival_time_utc"])
        if arrival <= departure:
            raise ValueError("Invalid leg")
        if not result and (origin not in origins or departure.astimezone(zone).date() != day):
            raise ValueError("Departure airport or local date mismatch")
        if last_arrival is not None and (origin != result[-1]["destination"] or departure <= last_arrival):
            raise ValueError("Invalid connection")
        carrier = part.get("marketing_carrier_code") or leg.get("carrier")
        airline = part.get("operating_carrier_name") or carrier
        number = str(part.get("flight_number") or "").strip()
        if not number or not airline:
            raise ValueError("Missing flight details")
        if carrier and number.isdecimal():
            number = f"{carrier}{number}"
        result.append(dict(origin=origin, destination=destination, depart_tz=zone.key, arrive_tz=arrival_zone.key,
                           depart_utc=format_utc(departure), arrive_utc=format_utc(arrival),
                           flight_number=number, airline=airline))
        last_arrival = arrival
    if not result or result[-1]["destination"] not in destinations:
        raise ValueError("Arrival airport mismatch")
    return result


def _parse_pair(row, origins, destinations, start, end, observed):
    price = row["price"]
    amount = Decimal(str(price["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    currency = price["currency"].strip().upper()
    if (not amount.is_finite() or amount <= 0 or len(currency) != 3
            or price.get("status") in {"unavailable", "sold_out"}):
        raise ValueError("Invalid fare")
    out = _segments(row["outbound"], origins, destinations, start)
    back = _segments(row["inbound"], destinations, origins, end)
    if parse_utc(out[-1]["arrive_utc"]) >= parse_utc(back[0]["depart_utc"]):
        raise ValueError("Return before arrival")
    fare = Offer(amount, out + back, observed, str(row.get("ignav_id") or ""), currency)
    return FlightPair(out, back, (fare,))


def search_ignav(origin: str, destination: str, origins: tuple[str, ...], destinations: tuple[str, ...],
                 start: date, end: date) -> tuple[list[FlightPair], int]:
    client = IgnavAdapter(api_key=os.environ["IGNAV_API_KEY"].strip())
    try:
        data = client.round_trip_data(_query_code(origin, origins), _query_code(destination, destinations),
                                      start.isoformat(), end.isoformat())
    except AdapterError:
        raise ProviderError("FLIGHT_SEARCH_FAILED", "Ignav could not complete the search. Please try again later.") from None
    finally:
        client.close()
    if not isinstance(data, dict) or not isinstance(data.get("itineraries"), list):
        raise ProviderError("PROVIDER_RESPONSE", "Ignav returned an incomplete response. Please try again.", 502)
    if not data["itineraries"]:
        raise ProviderError("NO_MATCHING_FARES", "No round-trip fares found. Try other dates or airports.", 422)
    observed = live_clock()
    pairs = []
    for row in data["itineraries"]:
        try:
            pairs.append(_parse_pair(row, origins, destinations, start, end, observed))
        except (AdapterError, ValueError, TypeError, KeyError, AttributeError, InvalidOperation, OverflowError):
            continue
    if not pairs:
        raise ProviderError("UNVERIFIED_FLIGHTS", "Could not verify both flights, their dates and the round-trip fare.", 502)
    pairs = [pair for pair in pairs if parse_utc(pair.outbound[0]["depart_utc"]) > observed]
    if not pairs:
        raise ProviderError("NO_OUTBOUND_FLIGHTS", "No flights remain on this date. Try another departure date.", 422)
    if all(pair.fares[0].currency == "CNY" for pair in pairs):
        return pairs, 1

    # One rate lookup per search. Never compare or charge unconverted foreign fares as CNY.
    fx_client = LiveFxAdapter()
    try:
        rates = {r.from_: r for r in fx_client.rates()
                 if r.to == "CNY" and Decimal(r.rate).is_finite() and Decimal(r.rate) > 0}
    except (AdapterError, InvalidOperation, ValueError, TypeError, AttributeError):
        rates = {}
    finally:
        fx_client.close()
    for pair in pairs:
        currency = pair.fares[0].currency
        if currency != "CNY":
            pair.fx = rates.get(currency)
    priced = [pair for pair in pairs if pair.fares[0].currency == "CNY" or pair.fx]
    if not priced:
        raise ProviderError("UNKNOWN_FX", "Could not convert the fare to CNY. Please try again later.")
    return priced, 2
