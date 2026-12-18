"""Account-owned live flight plans. Provider calls finish before the SQLite write transaction."""
from datetime import date
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.adapters.live_flights import ProviderError
from app.agent.flight_intent import FlightDetails, understand
from app.agent.live_planner import plan_flights
from app.api.deps import CurrentUser, DB
from app.db.models import AgentRun, ItineraryVersion, Trip, TripInputVersion
from app.db.repository import finish_candidate

router = APIRouter(prefix="/api/v1/flight-itineraries", tags=["live flight planning"])
_guard = Lock()
_pending: set[str] = set()
_recent: dict[str, list[float]] = {}


class FlightRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    origin: str = Field(min_length=1, max_length=80)
    destination: str = Field(min_length=1, max_length=80)
    start_date: date
    end_date: date
    model_consent: StrictBool = False


def fail(status, code, message):
    return HTTPException(status, detail={"code": code, "message": message, "field": None})


def _existing(db, trip_id, fingerprint):
    row = db.execute(select(AgentRun, ItineraryVersion.id).join(ItineraryVersion, ItineraryVersion.run_id == AgentRun.id)
                     .where(AgentRun.trip_id == trip_id)).first()
    if row is None:
        return None
    if row[0].tool_logs_json[0]["request_hash"] != fingerprint:
        raise fail(409, "KEY_REUSED", "This request key was already used for a different search.")
    return {"trip_id": trip_id, "version_id": row[1], "run_id": row[0].id}


@router.post("", status_code=201)
def create_flight_plan(body: FlightRequest, db: DB, user: CurrentUser,
                       key: Annotated[UUID, Header(alias="Idempotency-Key")]):
    return _run(body, db, user.id, key)


class AgentTurn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=1, max_length=1500)
    context: FlightDetails = Field(default_factory=FlightDetails)
    last_question: str = Field(default="", max_length=320)
    timezone: str = Field(min_length=1, max_length=80)
    model_consent: Literal[True]


@router.post("/agent")
def agent_turn(body: AgentTurn, db: DB, user: CurrentUser,
               key: Annotated[UUID, Header(alias="Idempotency-Key")]):
    result = _run(body, db, user.id, key)
    if "question" in result:
        return {"kind": "clarification", **result}
    return {"kind": "planned", **result}


def _run(body: FlightRequest | AgentTurn, db, user_id: str, key: UUID):
    agent = isinstance(body, AgentTurn)
    namespace = "flight-agent" if agent else "flights"
    trip_id = str(uuid5(NAMESPACE_URL, f"smarttrip:{namespace}:{user_id}:{key}"))
    fingerprint = sha256(body.model_dump_json().encode()).hexdigest()
    existing = _existing(db, trip_id, fingerprint)
    if existing:
        return existing
    db.rollback()
    with _guard:
        now = monotonic()
        for owner in list(_recent):
            _recent[owner] = [t for t in _recent[owner] if now - t < 60]
            if not _recent[owner]:
                del _recent[owner]
        if user_id in _pending or len(_recent.get(user_id, [])) >= 4 or len(_pending) >= 8:
            raise fail(429, "SEARCH_BUSY", "A search is active or the search limit was reached. Try again shortly.")
        _recent.setdefault(user_id, []).append(now)
        _pending.add(user_id)
    try:
        options = {}
        if isinstance(body, AgentTurn):
            details, question = understand(body.message, body.context, body.last_question, body.timezone)
            if question:
                return {"question": question, "context": details.model_dump(mode="json")}
            options = details.model_dump(include={"preference", "nonstop_only", "fare_limit_cny"})
            body = FlightRequest(**details.model_dump(exclude=set(options)), model_consent=True)
        try:
            draft, zone, external_calls = plan_flights(
                body.origin, body.destination, body.start_date, body.end_date, body.model_consent, **options
            )
        except ProviderError as exc:
            if agent and exc.status == 422:
                return {"question": str(exc), "context": details.model_dump(mode="json")}
            raise
        trip = Trip(id=trip_id, title=f"{body.origin} → {body.destination}", owner_user_id=user_id,
                    model_consent=body.model_consent)
        db.add(trip)
        db.flush()
        # No user budget has been allocated. Live versions expose fare totals and omit headroom.
        input_row = TripInputVersion(trip_id=trip.id, version_num=1, origin=body.origin,
                                     destination=body.destination, start_date=body.start_date, end_date=body.end_date,
                                     timezone=zone, currency="CNY", budget_amount="0.00")
        db.add(input_row)
        db.flush()
        trip.current_input_version_id = input_row.id
        run = AgentRun(trip_id=trip_id, input_version_id=input_row.id, status="Running",
                       planner_mode="live_flights_ai" if body.model_consent else "live_flights",
                       external_calls_count=external_calls, model_calls_count=int(body.model_consent) + int(agent),
                       tool_logs_json=[{"request_hash": fingerprint}])
        db.add(run)
        db.flush()
        saved = finish_candidate(db, user_id, trip_id, run.id, draft)
        return {"trip_id": trip_id, "run_id": run.id, "version_id": saved["version_id"]}
    except ProviderError as exc:
        raise fail(exc.status, exc.code, str(exc)) from None
    except IntegrityError:
        db.rollback()
        existing = _existing(db, trip_id, fingerprint)
        if existing:
            return existing
        raise
    finally:
        with _guard:
            _pending.discard(user_id)
