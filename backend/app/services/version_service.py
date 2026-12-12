"""行程版本的读取与状态变更（P4 负责，UC-06/08）。

路由在 app/api/versions.py；这里放规则，便于单独阅读和测试。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import parse_utc
from app.db.models import EvidenceSnapshot, ItineraryVersion
from app.db.repository import get_version, lock_owned_trip, not_found, require_owned_trip


def utc_text(value: datetime) -> str:
    return value.replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_versions(db: Session, user_id: str, trip_id: str) -> dict[str, Any]:
    trip = require_owned_trip(db, user_id, trip_id)
    versions = db.scalars(
        select(ItineraryVersion)
        .where(ItineraryVersion.trip_id == trip_id)
        .order_by(ItineraryVersion.version_num.desc())
    ).all()
    return {
        "trip_id": trip_id,
        "current_accepted_version_id": trip.current_accepted_version_id,
        "versions": [
            {
                "version_id": v.id,
                "version_num": v.version_num,
                "state": v.state,
                "validation_status": v.validation_status,
                "created_at": utc_text(v.created_at),
            }
            for v in versions
        ],
    }


def api_error(status: int, code: str, message: str, field: str | None = None) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message, "field": field})


def owned_version(db: Session, trip_id: str, version_id: str) -> ItineraryVersion:
    version = db.scalar(select(ItineraryVersion).where(
        ItineraryVersion.id == version_id, ItineraryVersion.trip_id == trip_id,
    ))
    if version is None:
        raise not_found("Version")
    return version


def _expired_sources(db: Session, version: ItineraryVersion, now: datetime) -> list[str]:
    snapshots = db.scalars(select(EvidenceSnapshot).where(
        EvidenceSnapshot.id.in_(version.evidence_snapshot_ids_json),
    )).all()
    if len(snapshots) != len(version.evidence_snapshot_ids_json):
        return ["(missing evidence)"]
    return [s.source_id for s in snapshots if parse_utc(s.expires_at) <= now]


def accept_version(
    db: Session, user_id: str, trip_id: str, version_id: str,
    base_version_id: str | None, idempotency_key: str, now: datetime,
) -> dict[str, Any]:
    trip = lock_owned_trip(db, user_id, trip_id)

    repeated = db.scalar(select(ItineraryVersion).where(
        ItineraryVersion.trip_id == trip_id, ItineraryVersion.idempotency_key == idempotency_key,
    ))
    if repeated is not None:
        db.rollback()
        if repeated.id != version_id:
            raise api_error(409, "IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was already used for another version.", "Idempotency-Key")
        return get_version(db, user_id, trip_id, version_id)

    version = owned_version(db, trip_id, version_id)
    if version.state != "Candidate":
        raise api_error(409, "VERSION_NOT_CANDIDATE", f"Only candidate versions can be accepted; this one is {version.state}.")
    if base_version_id != trip.current_accepted_version_id:
        raise api_error(409, "VERSION_CONFLICT", "Another version was accepted meanwhile. Reload and review again.", "base_version_id")
    if version.input_version_id != trip.current_input_version_id:
        raise api_error(409, "INPUT_VERSION_CONFLICT", "The trip inputs changed after this version was planned.")
    if version.validation_status != "Valid against evidence":
        raise api_error(422, "NOT_VALID", f"Only versions that are Valid against evidence can be accepted; this one is {version.validation_status}.")
    expired = _expired_sources(db, version, now)
    if expired:
        raise api_error(422, "EVIDENCE_EXPIRED", f"Evidence expired: {', '.join(expired)}. Plan again to refresh it.")

    if trip.current_accepted_version_id is not None:
        previous = db.get(ItineraryVersion, trip.current_accepted_version_id)
        if previous is not None:
            previous.state = "Historical"
    version.state = "Accepted"
    version.accepted_at = now.astimezone(timezone.utc).replace(tzinfo=None)
    version.idempotency_key = idempotency_key
    trip.current_accepted_version_id = version.id
    db.commit()
    return get_version(db, user_id, trip_id, version_id)


def reject_version(db: Session, user_id: str, trip_id: str, version_id: str) -> dict[str, Any]:
    lock_owned_trip(db, user_id, trip_id)
    version = owned_version(db, trip_id, version_id)
    if version.state == "Candidate":
        version.state = "Rejected"
        db.commit()
    elif version.state == "Rejected":
        db.rollback()
    else:
        raise api_error(409, "VERSION_NOT_CANDIDATE", f"Only candidate versions can be rejected; this one is {version.state}.")
    return get_version(db, user_id, trip_id, version_id)
