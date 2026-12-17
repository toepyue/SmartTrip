"""行程版本路由（P4 负责，UC-06/08/09）。

- GET  /api/v1/trips/{id}/versions                     列出本行程的版本与当前已接受版本
- GET  /api/v1/trips/{id}/versions/{ver_id}            查看方案与证据
- POST /api/v1/trips/{id}/versions/{ver_id}/accept     原子化接受（乐观锁+幂等）
- POST /api/v1/trips/{id}/versions/{ver_id}/reject     拒绝
- GET  /api/v1/trips/{id}/versions/{ver_id}/export     导出 HTML/ICS
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, ConfigDict

from app.adapters.base import demo_clock, live_clock, live_ready
from app.api.deps import CurrentUser, DB
from app.db.repository import get_version, require_owned_trip
from app.services.export_service import render_html, render_ics
from app.services.version_service import accept_version, list_versions, reject_version

router = APIRouter(prefix="/api/v1/trips/{trip_id}/versions", tags=["versions"])


def get_clock() -> datetime:
    # LIVE 用真实时钟（accept 发生在观测之后，无时序问题）；MOCK 用受控演示时钟。
    return live_clock() if live_ready() else demo_clock()


Clock = Annotated[datetime, Depends(get_clock)]


class AcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_version_id: str | None


@router.get("")
def read_versions(trip_id: str, db: DB, user: CurrentUser) -> dict[str, Any]:
    return list_versions(db, user.id, trip_id)


@router.get("/{version_id}")
def read_version(trip_id: str, version_id: str, db: DB, user: CurrentUser) -> dict[str, Any]:
    # 归属校验与 404 都在 get_version 里完成；这里只取当前登录账号
    return get_version(db, user.id, trip_id, version_id)


@router.post("/{version_id}/accept")
def accept(
    trip_id: str, version_id: str, body: AcceptRequest, db: DB, user: CurrentUser, now: Clock,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> dict[str, Any]:
    version = get_version(db, user.id, trip_id, version_id)
    if any(source["mode"] == "LIVE" for source in version["evidence"]):
        now = datetime.now(timezone.utc)
    return accept_version(db, user.id, trip_id, version_id, body.base_version_id, idempotency_key, now)


@router.post("/{version_id}/reject")
def reject(trip_id: str, version_id: str, db: DB, user: CurrentUser) -> dict[str, Any]:
    return reject_version(db, user.id, trip_id, version_id)


@router.get("/{version_id}/export")
def export(
    trip_id: str, version_id: str, db: DB, user: CurrentUser, now: Clock,
    fmt: Annotated[Literal["html", "ics"], Query(alias="format")] = "html",
) -> Response:
    trip = require_owned_trip(db, user.id, trip_id)
    version = get_version(db, user.id, trip_id, version_id)
    if any(source["mode"] == "LIVE" for source in version["evidence"]):
        now = datetime.now(timezone.utc)
    filename = f"smarttrip-trip-v{version['version_num']}.{fmt}"
    if fmt == "ics":
        body, media = render_ics(version, trip.title, now), "text/calendar; charset=utf-8"
    else:
        body, media = render_html(version, trip.title), "text/html; charset=utf-8"
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})
