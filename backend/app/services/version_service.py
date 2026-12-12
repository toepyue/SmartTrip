"""行程版本的读取与状态变更（P4 负责，UC-06/08）。

路由在 app/api/versions.py；这里放规则，便于单独阅读和测试。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ItineraryVersion
from app.db.repository import require_owned_trip


def _utc_text(value: datetime) -> str:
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
                "created_at": _utc_text(v.created_at),
            }
            for v in versions
        ],
    }
