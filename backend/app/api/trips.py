"""Trip creation, confirmed inputs, and account-scoped trip management."""
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DB, owned_trip
from app.api.trip_inputs import (
    REQUIRED_FIELDS,
    ConfirmedInput,
    ConfirmedTrip,
    ConfirmTrip,
    CreatedTrip,
    CreateTrip,
    NonEmpty,
    TripDraft,
    build_draft,
    confirmed_fields,
    invalid_input,
    tokyo_fixture,
)
from app.db.models import AuditLog, ItineraryVersion, Trip, TripInputVersion
from app.db.repository import confirm_input, get_confirmed_input, get_version_input, lock_owned_trip
from app.services.goal_extractor import extract_goal

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


class TripSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str


class TripListItem(TripSummary):
    start_date: date | None = None
    end_date: date | None = None


def summarize_trips(db: Session, trips: list[Trip]) -> list[TripListItem]:
    """Attach dates: the accepted plan's inputs if any, otherwise the latest confirmed inputs."""
    accepted_ids = [t.current_accepted_version_id for t in trips if t.current_accepted_version_id]
    accepted_inputs = dict(db.execute(
        select(ItineraryVersion.id, ItineraryVersion.input_version_id).where(ItineraryVersion.id.in_(accepted_ids))
    ).all()) if accepted_ids else {}
    input_for = {
        t.id: accepted_inputs.get(t.current_accepted_version_id) or t.current_input_version_id for t in trips
    }
    wanted = [i for i in input_for.values() if i]
    dates = {
        row.id: (row.start_date, row.end_date)
        for row in db.execute(
            select(TripInputVersion.id, TripInputVersion.start_date, TripInputVersion.end_date)
            .where(TripInputVersion.id.in_(wanted))
        )
    } if wanted else {}
    items = []
    for t in trips:
        start, end = dates.get(input_for[t.id], (None, None))
        items.append(TripListItem(id=t.id, title=t.title, start_date=start, end_date=end))
    return items


class RenameTrip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ConsentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calendar_consent: StrictBool | None = None
    model_consent: StrictBool | None = None


class ExtractGoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_goal: NonEmpty
    use_llm: StrictBool = True


class ExtractGoalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: TripDraft
    missing_fields: list[str]
    extractor: Literal["llm", "rule_fallback"]
    warnings: list[str]


@router.post("/extract", response_model=ExtractGoalResponse)
def extract_trip_goal(data: ExtractGoalRequest, user: CurrentUser):
    """Preview-only natural language extraction (no Trip DB row created)."""
    result = extract_goal(data.raw_goal, use_llm=data.use_llm)
    return ExtractGoalResponse(
        draft=result.draft,
        missing_fields=result.missing_fields,
        extractor=result.extractor,
        warnings=result.warnings,
    )


@router.post("", response_model=CreatedTrip, status_code=201)
def create_trip(data: CreateTrip, db: DB, user: CurrentUser):
    draft = build_draft(data)
    trip = Trip(owner_user_id=user.id, title=draft.destination or "Untitled trip", raw_goal=data.raw_goal)
    db.add(trip)
    db.flush()
    result = CreatedTrip(
        trip_id=trip.id, draft=draft,
        missing_fields=[field for field in REQUIRED_FIELDS if getattr(draft, field) is None],
    )
    db.commit()
    return result


@router.get("", response_model=list[TripListItem])
def list_trips(db: DB, user: CurrentUser):
    trips = db.scalars(select(Trip).where(Trip.owner_user_id == user.id).order_by(Trip.title, Trip.id)).all()
    return summarize_trips(db, list(trips))


@router.get("/{trip_id}", response_model=TripListItem)
def read_trip(db: DB, trip: Annotated[Trip, Depends(owned_trip)]):
    return summarize_trips(db, [trip])[0]


@router.patch("/{trip_id}", response_model=TripSummary)
def rename_trip(trip_id: str, data: RenameTrip, db: DB, user: CurrentUser):
    trip = lock_owned_trip(db, user.id, trip_id)
    trip.title = data.title
    trip.title_is_custom = True
    result = TripSummary.model_validate(trip)
    db.commit()
    return result


@router.post("/{trip_id}/inputs/confirm", response_model=ConfirmedTrip)
def confirm_trip_input(data: ConfirmTrip, db: DB, user: CurrentUser, trip: Annotated[Trip, Depends(owned_trip)]):
    return confirm_input(db, user.id, trip.id, confirmed_fields(data))


class VersionInput(ConfirmedInput):
    raw_goal: str | None


@router.get("/{trip_id}/versions/{version_id}/input", response_model=VersionInput)
def read_version_input(trip_id: str, version_id: str, db: DB, user: CurrentUser):
    return get_version_input(db, user.id, trip_id, version_id)


@router.get("/{trip_id}/inputs/current", response_model=ConfirmedInput)
def read_current_input(trip_id: str, db: DB, user: CurrentUser):
    return get_confirmed_input(db, user.id, trip_id, None)


@router.post("/{trip_id}/consent")
def update_consent(trip_id: str, data: ConsentUpdate, db: DB, user: CurrentUser):
    trip = lock_owned_trip(db, user.id, trip_id)
    changes = data.model_dump(exclude_none=True)
    if not changes:
        raise invalid_input("consent", "Provide at least one consent setting.")
    if data.calendar_consent is not None:
        trip.calendar_consent = data.calendar_consent
    if data.model_consent is not None:
        trip.model_consent = data.model_consent
    db.add(AuditLog(trip_id=trip.id, user_id=user.id, event_type="consent_updated", metadata_json=changes))

    preview = []
    if trip.calendar_consent and trip.current_input_version_id:
        confirmed = get_confirmed_input(db, user.id, trip_id, trip.current_input_version_id)
        preview = _calendar_preview(confirmed)
    result = {
        "trip_id": trip.id, "calendar_consent": trip.calendar_consent,
        "model_consent": trip.model_consent, "busy_slots": preview,
    }
    db.commit()
    return result


def _calendar_preview(confirmed: dict) -> list[dict]:
    fixture = tokyo_fixture()
    if confirmed["destination"].casefold() != fixture["meta"]["destination"].casefold():
        return []
    zone = ZoneInfo(confirmed["timezone"])
    start_date, end_date = date.fromisoformat(confirmed["start_date"]), date.fromisoformat(confirmed["end_date"])
    return [
        slot for slot in fixture["calendar_busy"]
        if start_date <= datetime.fromisoformat(slot["start_utc"]).astimezone(zone).date()
        and (datetime.fromisoformat(slot["end_utc"]) - timedelta(microseconds=1)).astimezone(zone).date() <= end_date
    ]


@router.delete("/{trip_id}", status_code=204, response_class=Response)
def delete_trip(db: DB, trip: Annotated[Trip, Depends(owned_trip)], confirm: bool = False):
    if not confirm:
        raise invalid_input("confirm", "Confirm that you want to delete this trip.")
    db.delete(trip)
    db.commit()
    return Response(status_code=204)
