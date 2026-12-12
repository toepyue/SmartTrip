"""行程版本路由（P4 负责，UC-06/08/09）。

- GET  /api/v1/trips/{id}/versions                     列出本行程的版本与当前已接受版本
- GET  /api/v1/trips/{id}/versions/{ver_id}            查看方案与证据
- POST /api/v1/trips/{id}/versions/{ver_id}/accept     原子化接受（乐观锁+幂等）（M3）
- POST /api/v1/trips/{id}/versions/{ver_id}/reject     拒绝（M3）
- GET  /api/v1/trips/{id}/versions/{ver_id}/export     导出 HTML/ICS（M3）
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import CurrentUser, DB
from app.db.repository import get_version
from app.services.version_service import list_versions

router = APIRouter(prefix="/api/v1/trips/{trip_id}/versions", tags=["versions"])


@router.get("")
def read_versions(trip_id: str, db: DB, user: CurrentUser) -> dict[str, Any]:
    return list_versions(db, user.id, trip_id)


@router.get("/{version_id}")
def read_version(trip_id: str, version_id: str, db: DB, user: CurrentUser) -> dict[str, Any]:
    # 归属校验与 404 都在 get_version 里完成；这里只取当前登录账号
    return get_version(db, user.id, trip_id, version_id)
