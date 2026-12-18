"""Validation and conservative extraction for the first-round trip form."""
from datetime import date, timedelta
from functools import cache
import json
from pathlib import Path
import re
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator


NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Amount = Annotated[str, StringConstraints(pattern=r"^[0-9]+(?:\.[0-9]+)?$")]
SUPPORTED_CURRENCIES = ("CNY", "USD", "EUR", "GBP", "JPY", "HKD", "SGD")
Currency = Literal["CNY", "USD", "EUR", "GBP", "JPY", "HKD", "SGD"]
ISO_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
REQUIRED_FIELDS = ("origin", "destination", "start_date", "end_date", "timezone", "budget_amount", "currency")


class TripModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FixedEvent(TripModel):
    id: NonEmpty
    title: NonEmpty
    start_utc: AwareDatetime
    end_utc: AwareDatetime
    tz: NonEmpty
    location: str | None = None
    locked: Literal[True] = True

    @field_validator("start_utc", "end_utc", mode="before")
    @classmethod
    def require_utc_text(cls, value):
        if not isinstance(value, str) or not re.fullmatch(
            ISO_DATE + r"T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value,
        ):
            raise ValueError("Use an ISO 8601 UTC timestamp.")
        return value


class TripFields(TripModel):
    fixed_events: list[FixedEvent] = Field(default_factory=list)
    preferences: list[NonEmpty] = Field(default_factory=list)

    @field_validator("start_date", "end_date", check_fields=False, mode="before")
    @classmethod
    def require_date_text(cls, value):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(ISO_DATE, value)):
            raise ValueError("Use a date in YYYY-MM-DD format.")
        return value


class TripDraft(TripFields):
    origin: NonEmpty | None = None
    destination: NonEmpty | None = None
    start_date: date | None = None
    end_date: date | None = None
    timezone: NonEmpty | None = None
    budget_amount: Amount | None = None
    currency: Currency | None = None


class CreateTrip(TripModel):
    raw_goal: str | None = None
    draft: TripDraft | None = None

    @field_validator("raw_goal")
    @classmethod
    def normalize_raw_goal(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class CreatedTrip(TripModel):
    trip_id: str
    draft: TripDraft
    missing_fields: list[str]


class ConfirmTrip(TripFields):
    origin: NonEmpty
    destination: NonEmpty
    start_date: date
    end_date: date
    timezone: NonEmpty
    budget_amount: Amount
    currency: Currency


class ConfirmedTrip(TripModel):
    trip_id: str
    input_version_id: str
    version_num: int
    status: Literal["confirmed"]


class ConfirmedInput(ConfirmTrip, ConfirmedTrip):
    pass


def invalid_input(field: str, message: str) -> HTTPException:
    return HTTPException(400, detail={"code": "INVALID_INPUT", "message": message, "field": field})


@cache
def tokyo_fixture() -> dict:
    path = Path(__file__).resolve().parents[1] / "adapters" / "fixtures" / "tokyo.json"
    return json.loads(path.read_text(encoding="utf-8"))


def build_draft(request: CreateTrip) -> TripDraft:
    if not request.raw_goal and not (request.draft and request.draft.model_fields_set):
        raise invalid_input("raw_goal", "Provide a travel goal or draft fields.")
    fields = _extract_demo_fields(request.raw_goal or "")
    if request.draft is not None:
        fields.update(request.draft.model_dump(mode="json", exclude_unset=True))
        if "destination" in request.draft.model_fields_set and "timezone" not in request.draft.model_fields_set:
            demo = tokyo_fixture()["meta"]
            destination = request.draft.destination
            fields["timezone"] = (
                demo["timezone"]
                if destination and destination.casefold() == demo["destination"].casefold() else None
            )
    return TripDraft.model_validate(fields)


def _extract_demo_fields(goal: str) -> dict:
    demo = tokyo_fixture()["meta"]
    origin, destination = re.escape(demo["origin"]), re.escape(demo["destination"])
    fields = {}
    if re.search(
        rf"(?:^\s*|\b(?:to|in|visit)\s+){destination}\b", goal, re.IGNORECASE,
    ) and not re.search(
        rf"\b{destination}\s*(?:and\b|or\b|/|、|或|和)|(?:\bor\s+|[、或]){destination}\b",
        goal, re.IGNORECASE,
    ):
        fields.update(destination=demo["destination"], timezone=demo["timezone"])
    if re.search(rf"\bfrom\s+{origin}\b|\b{origin}\s+(?:to\b|→)", goal, re.IGNORECASE):
        fields["origin"] = demo["origin"]
    amounts = re.findall(
        r"\b(CNY|JPY)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?(?![0-9]|,[0-9])",
        goal, re.IGNORECASE,
    )
    if len(amounts) == 1:
        currency, whole, fraction = amounts[0]
        digits = fraction.removeprefix(".").ljust(2, "0")
        fields.update(currency=currency.upper(), budget_amount=whole.replace(",", "") + "." + digits)
    dates = re.findall(rf"\b{ISO_DATE}\b", goal)
    if len(dates) == 2:
        try:
            start, end = map(date.fromisoformat, dates)
        except ValueError:
            return fields
        if start <= end:
            fields.update(start_date=dates[0], end_date=dates[1])
    return fields


def confirmed_fields(data: ConfirmTrip) -> dict:
    if data.end_date < data.start_date:
        raise invalid_input("end_date", "End date must be on or after the start date.")
    if re.search(r"[/;、]|\s+(?:or|and)\s+|(?:或者|以及)", data.destination, re.IGNORECASE):
        raise invalid_input("destination", "Choose a single destination.")
    try:
        trip_zone = ZoneInfo(data.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise invalid_input("timezone", "Use a valid IANA time zone.") from exc

    events = sorted(data.fixed_events, key=lambda item: item.start_utc)
    seen = set()
    previous_end = None
    for item in events:
        try:
            ZoneInfo(item.tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise invalid_input("fixed_events", "Use a valid IANA time zone for each event.") from exc
        if item.id in seen or item.start_utc >= item.end_utc:
            raise invalid_input("fixed_events", "Events need unique IDs and an end after their start.")
        try:
            local_start = item.start_utc.astimezone(trip_zone).date()
            local_end = (item.end_utc - timedelta(microseconds=1)).astimezone(trip_zone).date()
        except OverflowError as exc:
            raise invalid_input("fixed_events", "Event time is outside the local calendar.") from exc
        if local_start < data.start_date or local_end > data.end_date:
            raise invalid_input("fixed_events", "Fixed events must be inside the trip dates.")
        if previous_end is not None and item.start_utc < previous_end:
            raise invalid_input("fixed_events", "Fixed events cannot overlap.")
        seen.add(item.id)
        previous_end = item.end_utc

    return {
        **data.model_dump(exclude={"fixed_events", "preferences"}),
        "fixed_events_json": [item.model_dump(mode="json") for item in data.fixed_events],
        "preferences_json": data.preferences,
    }
