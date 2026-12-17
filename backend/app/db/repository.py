"""Account-scoped persistence shared by the trip, planning, and version routes."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, TypedDict

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import AgentRun, EvidenceSnapshot, ItineraryVersion, Trip, TripInputVersion


class CandidateDraft(TypedDict):
    items: list[dict[str, Any]]
    validation: dict[str, Any]
    evidence: list[dict[str, Any]]


def not_found(resource: str) -> HTTPException:
    return HTTPException(404, detail={
        "code": "NOT_FOUND", "message": f"{resource} not found.", "field": None,
    })


def require_owned_trip(db: Session, user_id: str, trip_id: str) -> Trip:
    trip = db.scalar(select(Trip).where(Trip.id == trip_id, Trip.owner_user_id == user_id))
    if trip is None:
        raise not_found("Trip")
    return trip


def lock_owned_trip(db: Session, user_id: str, trip_id: str) -> Trip:
    # SQLite has no SELECT FOR UPDATE. Take its write lock before reading version numbers.
    result = db.execute(
        update(Trip)
        .where(Trip.id == trip_id, Trip.owner_user_id == user_id)
        .values(updated_at=Trip.updated_at)
        .execution_options(synchronize_session=False)
    )
    if not result.rowcount:
        raise not_found("Trip")
    db.flush()
    return db.get(Trip, trip_id, populate_existing=True)


def confirm_input(
    db: Session, user_id: str, trip_id: str, fields: dict[str, Any], *, commit: bool = True,
) -> dict[str, Any]:
    try:
        trip = lock_owned_trip(db, user_id, trip_id)
        last_number = db.scalar(
            select(func.max(TripInputVersion.version_num)).where(TripInputVersion.trip_id == trip_id)
        )
        version = TripInputVersion(
            trip_id=trip_id, raw_goal=trip.raw_goal, version_num=(last_number or 0) + 1, **fields,
        )
        db.add(version)
        db.flush()
        trip.current_input_version_id = version.id
        if not trip.title_is_custom:
            trip.title = version.destination
        response = {
            "trip_id": trip_id, "input_version_id": version.id,
            "version_num": version.version_num, "status": version.status,
        }
        if commit:
            db.commit()
        else:
            db.flush()
        return response
    except Exception:
        db.rollback()
        raise


def get_confirmed_input(
    db: Session, user_id: str, trip_id: str, input_version_id: str | None,
) -> dict[str, Any]:
    trip = require_owned_trip(db, user_id, trip_id)
    row = db.scalar(select(TripInputVersion).where(
        TripInputVersion.id == trip.current_input_version_id,
        TripInputVersion.trip_id == trip_id,
        TripInputVersion.status == "confirmed",
    ))
    if row is None:
        raise HTTPException(409, detail={
            "code": "INPUT_NOT_CONFIRMED", "message": "Confirm the trip inputs first.", "field": None,
        })
    if input_version_id is not None and row.id != input_version_id:
        raise HTTPException(409, detail={
            "code": "INPUT_VERSION_CONFLICT",
            "message": "The confirmed inputs have changed.",
            "field": "input_version_id",
        })
    return _input_fields(row)


def get_version_input(db: Session, user_id: str, trip_id: str, version_id: str) -> dict[str, Any]:
    require_owned_trip(db, user_id, trip_id)
    row = db.scalar(select(TripInputVersion).join(
        ItineraryVersion, ItineraryVersion.input_version_id == TripInputVersion.id,
    ).where(
        ItineraryVersion.id == version_id, ItineraryVersion.trip_id == trip_id,
        TripInputVersion.trip_id == trip_id, TripInputVersion.status == "confirmed",
    ))
    if row is None:
        raise not_found("Version")
    return {**_input_fields(row), "raw_goal": row.raw_goal}


def _input_fields(row: TripInputVersion) -> dict[str, Any]:
    return {
        "trip_id": row.trip_id, "input_version_id": row.id, "version_num": row.version_num,
        "status": row.status, "origin": row.origin, "destination": row.destination,
        "start_date": row.start_date.isoformat(), "end_date": row.end_date.isoformat(),
        "timezone": row.timezone, "budget_amount": row.budget_amount, "currency": row.currency,
        "fixed_events": row.fixed_events_json, "preferences": row.preferences_json,
    }


def run_response(run: AgentRun, version_id: str | None) -> dict[str, Any]:
    return {
        "run_id": run.id, "trip_id": run.trip_id, "input_version_id": run.input_version_id,
        "status": run.status, "planner_mode": run.planner_mode, "version_id": version_id,
        "external_calls_count": run.external_calls_count, "model_calls_count": run.model_calls_count,
        "repair_attempts": run.repair_attempts, "estimated_cost_usd": run.estimated_cost_usd,
        "failure_reason": run.failure_reason,
    }


def finish_candidate(
    db: Session, user_id: str, trip_id: str, run_id: str, draft: CandidateDraft,
) -> dict[str, Any]:
    try:
        lock_owned_trip(db, user_id, trip_id)
        run = db.scalar(
            select(AgentRun).where(AgentRun.id == run_id, AgentRun.trip_id == trip_id)
            .execution_options(populate_existing=True)
        )
        if run is None:
            raise not_found("Run")
        existing_id = db.scalar(select(ItineraryVersion.id).where(
            ItineraryVersion.trip_id == trip_id, ItineraryVersion.run_id == run_id,
        ))
        if existing_id is not None or run.status not in {"Queued", "Running"}:
            response = run_response(run, existing_id)
        else:
            response = _save_new_candidate(db, run, draft)
        db.commit()
        return response
    except Exception:
        db.rollback()
        raise


def _save_new_candidate(db: Session, run: AgentRun, draft: CandidateDraft) -> dict[str, Any]:
    report = jsonable_encoder(draft["validation"], custom_encoder={Decimal: str})
    run_status = {
        "Valid against evidence": "Completed",
        "Invalid": "Needs attention",
        "Needs attention": "Needs attention",
    }[report["status"]]
    snapshots = [
        EvidenceSnapshot(
            trip_id=run.trip_id, source_id=source["source_id"], category=source["category"],
            mode=source["mode"], observed_at=source["observed_at"], expires_at=source["expires_at"],
            payload_json=jsonable_encoder(source["payload"], custom_encoder={Decimal: str}),
        )
        for source in draft["evidence"]
    ]
    db.add_all(snapshots)
    db.flush()
    last_number = db.scalar(
        select(func.max(ItineraryVersion.version_num)).where(ItineraryVersion.trip_id == run.trip_id)
    )
    version = ItineraryVersion(
        trip_id=run.trip_id, run_id=run.id, input_version_id=run.input_version_id,
        base_version_id=run.base_version_id, version_num=(last_number or 0) + 1,
        validation_status=report["status"], validation_report_json=report,
        items_json=jsonable_encoder(draft["items"], custom_encoder={Decimal: str}),
        evidence_snapshot_ids_json=[snapshot.id for snapshot in snapshots],
    )
    db.add(version)
    run.status = run_status
    run.failure_reason = (
        (" ".join(report.get("reasons", [])) or report["status"])
        if run_status == "Needs attention" else None
    )
    run.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.flush()
    return run_response(run, version.id)


def get_version(db: Session, user_id: str, trip_id: str, version_id: str) -> dict[str, Any]:
    require_owned_trip(db, user_id, trip_id)
    version = db.scalar(select(ItineraryVersion).where(
        ItineraryVersion.id == version_id, ItineraryVersion.trip_id == trip_id,
    ))
    if version is None:
        raise not_found("Version")
    snapshot_ids = version.evidence_snapshot_ids_json
    snapshots = {
        snapshot.id: {
            "source_id": snapshot.source_id, "category": snapshot.category, "mode": snapshot.mode,
            "observed_at": snapshot.observed_at, "expires_at": snapshot.expires_at,
            "payload": snapshot.payload_json,
        }
        for snapshot in db.scalars(select(EvidenceSnapshot).where(
            EvidenceSnapshot.trip_id == trip_id, EvidenceSnapshot.id.in_(snapshot_ids),
        ))
    }
    # Anchor the timeline to the confirmed dates, including an overnight outbound day.
    dates = {}
    if any(s["mode"] == "LIVE" for s in snapshots.values()):
        original = db.get(TripInputVersion, version.input_version_id)
        if original and original.trip_id == trip_id:
            dates = {"start_date": original.start_date.isoformat(), "end_date": original.end_date.isoformat()}
    return {
        **dates,
        "trip_id": trip_id, "version_id": version.id, "input_version_id": version.input_version_id,
        "base_version_id": version.base_version_id, "version_num": version.version_num,
        "state": version.state, "validation": version.validation_report_json,
        "items": version.items_json,
        "evidence": [snapshots[snapshot_id] for snapshot_id in snapshot_ids],
    }
