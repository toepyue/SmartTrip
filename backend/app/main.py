"""FastAPI application entry point.

已挂载：账号、行程/输入、计算与规划路由。版本、导出与模拟路由由 P4 提供后挂载。
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.adapters.base import live_ready, llm_ready
from app.api import agent_chat, auth, calculation, live_flights, planning, simulation, trips, versions
from app.api.trip_inputs import SUPPORTED_CURRENCIES
from app.config import settings
from app.db.database import engine, initialize_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database(engine)
    yield


app = FastAPI(title="SmartTrip API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)


@app.middleware("http")
async def protect_private_api(request: Request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        allowed = {str(request.base_url).rstrip("/"), *settings.cors_origins}
        if (origin is not None and origin not in allowed) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": {"code": "ORIGIN_DENIED", "message": "Origin not allowed.", "field": None}}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    error = exc.detail if isinstance(exc.detail, dict) else {"code": "HTTP_ERROR", "message": str(exc.detail), "field": None}
    return JSONResponse({"error": error}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # FastAPI validation details may contain raw credentials. Only expose a field name.
    field = exc.errors()[0]["loc"][-1] if exc.errors() else None
    return JSONResponse({"error": {"code": "INVALID_INPUT", "message": "Invalid request field.", "field": str(field) if field else None}}, status_code=400)


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "smarttrip", "version": app.version}


@app.get("/api/v1/system/mode", tags=["meta"])
def system_mode() -> dict:
    return {
        "data_mode": "LIVE" if live_ready() else "MOCK",
        "llm_enabled": llm_ready(),
        "supported_currencies": list(SUPPORTED_CURRENCIES),
    }


app.include_router(auth.router)
app.include_router(live_flights.router)
app.include_router(trips.router)

# 计算路由由 P1 实现并挂载，供计算契约与前端联调使用。
# 规划路由由 P1 提供并在此挂载，供生成/轮询/停止联调。
# 其余业务路由就绪后由各负责人提供 router，再由 P2 在此挂载。
app.include_router(calculation.router)
app.include_router(planning.router)
app.include_router(versions.router)
app.include_router(simulation.router)
app.include_router(agent_chat.router)
