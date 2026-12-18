"""Compare validated round-trip fares or combinations of separately priced one-way tickets."""
from datetime import date, datetime, timedelta
from hashlib import sha256
from heapq import nsmallest
from itertools import product
import json
from zoneinfo import ZoneInfo

from app.adapters.base import format_utc
from app.adapters.flight_pairs import FlightPair, search_ignav, use_ignav
from app.adapters.live_flights import ProviderError, airports, resolve_airports, search_fares
from app.agent.llm_planner import choose_flights
from app.calculation.budget import calculate_budget
from app.calculation.schemas import BudgetLine, CalculateBudgetRequest, FxRate
from app.config import settings


def _local_day(stamp, zone):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo(zone)).date()


def _pair_summary(index, pair: FlightPair):
    outbound, inbound = pair.outbound, pair.inbound
    arrival = _local_day(outbound[-1]["arrive_utc"], outbound[-1]["arrive_tz"])
    departure = _local_day(inbound[0]["depart_utc"], inbound[0]["depart_tz"])
    # Send the whole interval without enumerating every day for each candidate.
    free_days = None
    if (departure - arrival).days > 1:
        free_days = {"first": str(arrival + timedelta(days=1)), "last": str(departure - timedelta(days=1))}
    return {"pair": index, "total_cny": str(pair.total_cny), "free_days": free_days,
            "stops": [len(outbound) - 1, len(inbound) - 1],
            "flights": [[s["flight_number"], s["origin"], s["destination"], s["depart_utc"], s["arrive_utc"]]
                        for leg in (outbound, inbound) for s in leg]}


def _flight_items(segments, code: str, source_id: str):
    items = []
    for i, segment in enumerate(segments):
        for action, location, stamp, zone in (("Depart", "origin", "depart_utc", "depart_tz"),
                                               ("Arrive", "destination", "arrive_utc", "arrive_tz")):
            point = segment[location]
            items.append(dict(item_id=f"{code}-{i}-{action}", title=f"{action} {point} · {segment['airline']} {segment['flight_number']}",
                              start_utc=segment[stamp], end_utc=segment[stamp], tz=segment[zone],
                              locked=False, evidence_ids=[source_id]))
    return items


def _one_way_pairs(origins, destinations, start, end):
    outbound = search_fares(origins, destinations, start)
    if not outbound:
        raise ProviderError("NO_OUTBOUND_FLIGHTS", f"No outbound fares found for {start}. Try another date or airport.", 422)
    inbound = search_fares(destinations, origins, end)
    if not inbound:
        raise ProviderError("NO_RETURN_FLIGHTS", f"No return fares found for {end}. Try another date or airport.", 422)
    if min(o.arrival for o in outbound) >= max(o.departure for o in inbound):
        raise ProviderError("NO_COMPATIBLE_FLIGHTS", "No return flight departs after arrival. Try a longer stay.", 422)
    return (FlightPair(a.segments, b.segments, (a, b))
            for a, b in product(outbound, inbound) if a.arrival < b.departure)


def plan_flights(origin: str, destination: str, start: date, end: date, with_model: bool, *,
                 preference: str = "balanced", nonstop_only: bool = False, fare_limit_cny: int | None = None):
    origins, destinations = resolve_airports(origin), resolve_airports(destination)
    if set(origins) & set(destinations):
        raise ProviderError("SAME_AIRPORT", "Choose different origin and destination airports.", 422)
    origin_zone = ZoneInfo(airports()[origins[0]]["tz"])
    if start < datetime.now(origin_zone).date():
        raise ProviderError("TRIP_DATES", "Choose an outbound date of today or later.", 422)
    if end < start:
        raise ProviderError("TRIP_DATES", "Choose a return date on or after the outbound date.", 422)
    if use_ignav():
        options, calls = search_ignav(origin, destination, origins, destinations, start, end)
    else:
        options, calls = _one_way_pairs(origins, destinations, start, end), 2

    candidates = (p for p in options
                  if (not nonstop_only or len(p.outbound) == len(p.inbound) == 1)
                  and (fare_limit_cny is None or p.total_cny <= fare_limit_cny))

    def rank(pair):
        cost = pair.total_cny
        legs = len(pair.outbound) + len(pair.inbound)
        return (legs, cost) if preference == "fewest_stops" else (cost, legs)

    pairs = nsmallest(8, candidates, key=rank)
    if not pairs:
        raise ProviderError("NO_MATCHING_FARES", "No round-trip fares match your preferences. "
                            "Would you like to change your dates, nonstop preference or flight budget?", 422)
    if preference != "balanced":
        best = rank(pairs[0])[0]
        pairs = [pair for pair in pairs if rank(pair)[0] == best]
    choice = None
    if with_model:
        summaries = [_pair_summary(i, pair) for i, pair in enumerate(pairs)]
        city = airports()[pairs[0].outbound[-1]["destination"]]["city"]
        choice = choose_flights(city, summaries)
    selected = pairs[choice.pair if choice else 0]
    combined = len(selected.fares) == 1
    provider = "Ignav" if combined else "Google Flights via SerpApi"
    labels = ("RoundTrip",) if combined else ("Outbound", "Return")
    items = _flight_items(selected.outbound, "Outbound", labels[0])
    items.extend(_flight_items(selected.inbound, "Return", labels[-1]))
    evidence, lines = [], []
    for label, offer in zip(labels, selected.fares, strict=True):
        evidence.append(dict(source_id=label, category="transport", mode="LIVE",
                             observed_at=format_utc(offer.observed_at),
                             expires_at=format_utc(offer.observed_at + timedelta(minutes=settings.ttl_transport_minutes)),
                             payload=dict(provider=provider, round_trip=combined, search_id=offer.search_id,
                                          price=str(offer.price), currency=offer.currency, segments=offer.segments)))
        lines.append(BudgetLine(item_id=label, category="transport", quantity=1,
                                unit_price=str(offer.price), currency=offer.currency, evidence_id=label))
    rates = {"CNY": FxRate(rate="1", evidence_id="CNY", observed_at=evidence[0]["observed_at"])}
    if fx := selected.fx:
        rates[fx.from_] = FxRate(rate=fx.rate, evidence_id=fx.source_id, observed_at=fx.observed_at)
        evidence.append(dict(source_id=fx.source_id, category="fx", mode=fx.mode, observed_at=fx.observed_at,
                             expires_at=fx.expires_at, payload=fx.raw))
    budget = calculate_budget(CalculateBudgetRequest(base_currency="CNY", confirmed_budget=None,
                                                    lines=lines, fx_rates=rates))
    pricing = "One round-trip fare" if combined else "Two separate one-way fare quotes"
    report = dict(status="Valid against evidence", reasons=[], assumptions=[
        pricing + " for one adult. Hotels and local expenses are excluded."],
        input_hash=sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest(),
        budget=budget.model_dump(), schedule=None,
        ai_assisted=with_model, day_ideas=[i.model_dump(mode="json") for i in choice.ideas] if choice else [])
    return {"items": items, "evidence": evidence, "validation": report}, selected.outbound[-1]["arrive_tz"], calls
