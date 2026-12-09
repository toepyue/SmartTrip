"""Account-scoped reads shared by the trip list and downstream trip routes."""
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.api.deps import CurrentUser, DB, owned_trip
from app.db.models import Trip

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


class TripSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str


@router.get("", response_model=list[TripSummary])
def list_trips(db: DB, user: CurrentUser):
    return db.scalars(select(Trip).where(Trip.owner_user_id == user.id).order_by(Trip.title, Trip.id)).all()


@router.get("/{trip_id}", response_model=TripSummary)
def read_trip(trip: Annotated[Trip, Depends(owned_trip)]):
    return trip
