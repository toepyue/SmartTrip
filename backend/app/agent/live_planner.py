"""Build a flight itinerary from two separately priced one-way searches."""
from datetime import date, datetime, timedelta
from hashlib import sha256
from heapq import nsmallest
from itertools import product
import json
from zoneinfo import ZoneInfo

from app.adapters.base import format_utc
from app.adapters.live_flights import Offer, ProviderError, airports, resolve_airports, search_fares
from app.agent.llm_planner import choose_flights
from app.calculation.budget import calculate_budget
from app.calculation.schemas import BudgetLine, CalculateBudgetRequest, FxRate
from app.config import settings


def _local_day(stamp, zone):
    return datetime.fromisoformat(stamp).astimezone(ZoneInfo(zone)).date()


def _pair_summary(index, outbound, inbound):
    arrival = _local_day(outbound.arrival, outbound.segments[-1]["arrive_tz"])
    departure = _local_day(inbound.departure, inbound.segments[0]["depart_tz"])
    # Send the whole interval without enumerating every day for each candidate.
    free_days = None
    if (departure - arrival).days > 1:
        free_days = {"first": str(arrival + timedelta(days=1)), "last": str(departure - timedelta(days=1))}
    return {"pair": index, "total_cny": str(outbound.price + inbound.price), "free_days": free_days,
            "stops": [len(outbound.segments) - 1, len(inbound.segments) - 1],
            "flights": [[s["flight_number"], s["origin"], s["destination"], s["depart_utc"], s["arrive_utc"]]
                        for offer in (outbound, inbound) for s in offer.segments]}


def _flight_items(offer: Offer, code: str):
    items = []
    for i, segment in enumerate(offer.segments):
        for action, location, stamp, zone in (("Depart", "origin", "depart_utc", "depart_tz"),
                                               ("Arrive", "destination", "arrive_utc", "arrive_tz")):
            point = segment[location]
            items.append(dict(item_id=f"{code}-{i}-{action}", title=f"{action} {point} · {segment['airline']} {segment['flight_number']}",
                              start_utc=segment[stamp], end_utc=segment[stamp], tz=segment[zone],
                              locked=False, evidence_ids=[code]))
    return items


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
    outbound = search_fares(origins, destinations, start)
    if not outbound:
        raise ProviderError("NO_OUTBOUND_FLIGHTS", f"No outbound fares found for {start}. Try another date or airport.", 422)
    inbound = search_fares(destinations, origins, end)
    if not inbound:
        raise ProviderError("NO_RETURN_FLIGHTS", f"No return fares found for {end}. Try another date or airport.", 422)
    if min(o.arrival for o in outbound) >= max(o.departure for o in inbound):
        raise ProviderError("NO_COMPATIBLE_FLIGHTS", "No return flight departs after arrival. Try a longer stay.", 422)
    candidates = ((a, b) for a, b in product(outbound, inbound)
                  if a.arrival < b.departure
                  and (not nonstop_only or len(a.segments) == len(b.segments) == 1)
                  and (fare_limit_cny is None or a.price + b.price <= fare_limit_cny))

    def rank(pair):
        cost = pair[0].price + pair[1].price
        legs = len(pair[0].segments) + len(pair[1].segments)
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
        summaries = [_pair_summary(i, a, b) for i, (a, b) in enumerate(pairs)]
        city = airports()[pairs[0][0].segments[-1]["destination"]]["city"]
        choice = choose_flights(city, summaries)
    a, b = pairs[choice.pair if choice else 0]
    evidence, items = [], []
    for label, offer in (("Outbound", a), ("Return", b)):
        items.extend(_flight_items(offer, label))
        evidence.append(dict(source_id=label, category="transport", mode="LIVE",
                             observed_at=format_utc(offer.observed_at),
                             expires_at=format_utc(offer.observed_at + timedelta(minutes=settings.ttl_transport_minutes)),
                             payload=dict(provider="Google Flights via SerpApi", search_id=offer.search_id,
                                          price=str(offer.price), currency="CNY", segments=offer.segments)))
    budget = calculate_budget(CalculateBudgetRequest(base_currency="CNY", confirmed_budget=None,
        lines=[BudgetLine(item_id=src["source_id"], category="transport", quantity=1,
                          unit_price=src["payload"]["price"], currency="CNY", evidence_id=src["source_id"])
               for src in evidence],
        fx_rates={"CNY": FxRate(rate="1", evidence_id="CNY", observed_at=evidence[0]["observed_at"])}))
    report = dict(status="Valid against evidence", reasons=[], assumptions=[
        "Two separate one-way fare quotes for one adult. Hotels and local expenses are excluded."],
        input_hash=sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest(),
        budget=budget.model_dump(), schedule=None,
        ai_assisted=with_model, day_ideas=[i.model_dump(mode="json") for i in choice.ideas] if choice else [])
    return {"items": items, "evidence": evidence, "validation": report}, a.segments[-1]["arrive_tz"]
