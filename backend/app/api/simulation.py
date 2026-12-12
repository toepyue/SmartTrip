"""模拟交接路由（P4 负责，UC-10）。

- POST /api/v1/trips/{id}/simulations  幂等创建本地模拟回执（actual_charge="0.00"）
零真实财务影响；重复点击幂等（Idempotency-Key）。
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.api.deps import CurrentUser, DB
from app.api.versions import Clock
from app.services.simulation_service import create_simulation

router = APIRouter(prefix="/api/v1/trips/{trip_id}/simulations", tags=["simulation"])


class SimulationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str
    option_source_id: str
    acknowledged: bool


@router.post("", status_code=201)
def simulate(
    trip_id: str, body: SimulationRequest, db: DB, user: CurrentUser, now: Clock,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> JSONResponse:
    receipt, created = create_simulation(
        db, user.id, trip_id, body.version_id, body.option_source_id,
        body.acknowledged, idempotency_key, now,
    )
    return JSONResponse(receipt, status_code=201 if created else 200)
