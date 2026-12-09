"""Username/password authentication with revocable server-side sessions."""
import hashlib
import hmac
import secrets
import time
import unicodedata

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import COOKIE_NAME, CurrentUser, DB, session_digest
from app.db.models import LoginSession, User

router = APIRouter(prefix="/api/v1/auth", tags=["accounts"])
SESSION_TTL = 7 * 24 * 60 * 60


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=128)


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    username: str


def password_hash(password: str, salt: bytes) -> str:
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64 << 20)
    return f"scrypt:32768:8:3:{salt.hex()}:{digest.hex()}"


def begin_session(request: Request, response: Response, db: DB, user: User) -> None:
    now = int(time.time())
    old = request.cookies.get(COOKIE_NAME, "")
    db.execute(delete(LoginSession).where(or_(
        LoginSession.expires_at <= now, LoginSession.token_hash == session_digest(old),
    )))
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(token_hash=session_digest(token), user_id=user.id, expires_at=now + SESSION_TTL))
    db.commit()
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_TTL, path="/api",
                        httponly=True, secure=request.url.scheme == "https", samesite="lax")


@router.post("/register", status_code=201, response_model=Account)
def register(data: Credentials, request: Request, response: Response, db: DB):
    name = unicodedata.normalize("NFKC", data.username).strip()
    if not (3 <= len(name) <= 32 and all(c.isalnum() or c == "_" for c in name)):
        raise HTTPException(400, detail={"code": "INVALID_INPUT", "message": "Use 3–32 letters, numbers or underscores.", "field": "username"})
    password = data.password.get_secret_value()
    if len(password) < 10:
        raise HTTPException(400, detail={"code": "INVALID_INPUT", "message": "Use at least 10 characters.", "field": "password"})
    user = User(username=name, username_key=name.casefold(), password_hash=password_hash(password, secrets.token_bytes(16)))
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail={"code": "USERNAME_TAKEN", "message": "That username is already in use.", "field": "username"}) from None
    begin_session(request, response, db, user)
    return user


@router.post("/login", response_model=Account)
def login(data: Credentials, request: Request, response: Response, db: DB):
    name = unicodedata.normalize("NFKC", data.username).strip().casefold()
    user = db.scalar(select(User).where(User.username_key == name))
    # Do the same KDF work for an unknown account.
    salt = bytes.fromhex(user.password_hash.split(":")[4]) if user else bytes(16)
    candidate = password_hash(data.password.get_secret_value(), salt)
    if user is None or not hmac.compare_digest(candidate, user.password_hash):
        raise HTTPException(401, detail={"code": "INVALID_CREDENTIALS", "message": "Incorrect username or password.", "field": None})
    begin_session(request, response, db, user)
    return user


@router.get("/me", response_model=Account)
def me(user: CurrentUser):
    return user


@router.post("/logout", status_code=204)
def logout(request: Request, db: DB) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == session_digest(token)))
        db.commit()
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/api", httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return response
