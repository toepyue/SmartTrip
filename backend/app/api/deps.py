"""Server-side account and trip ownership dependencies."""
import hashlib
import time
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import LoginSession, Trip, User

DB = Annotated[Session, Depends(get_db)]
COOKIE_NAME = "smarttrip_session"


def session_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def current_user(request: Request, db: DB) -> User:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        user = db.scalar(select(User).join(LoginSession).where(
            LoginSession.token_hash == session_digest(token),
            LoginSession.expires_at > int(time.time()),
        ))
        if user is not None:
            return user
    raise HTTPException(401, detail={"code": "AUTH_REQUIRED", "message": "Please sign in.", "field": None})


CurrentUser = Annotated[User, Depends(current_user)]


def owned_trip(trip_id: str, db: DB, user: CurrentUser) -> Trip:
    trip = db.scalar(select(Trip).where(Trip.id == trip_id, Trip.owner_user_id == user.id))
    if trip is None:
        raise HTTPException(404, detail={"code": "NOT_FOUND", "message": "Trip not found.", "field": None})
    return trip
