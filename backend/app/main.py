"""FastAPI 入口。

当前仅挂载健康检查。孙琮贺（P2）维护健康检查，并在各业务路由就绪后将其挂载到应用。
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings

app = FastAPI(title="SmartTrip API", version="0.1.0")

# 前端开发服务器跨域（本地联调用）
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """探活端点，用于冒烟测试与部署检查。"""
    return {"status": "ok", "service": "smarttrip", "version": app.version}


# 各模块实现路由后，由 P2 在此挂载对应 router。
# 计算路由由 P1 实现并先行挂载，供计算契约与前端联调使用。
from app.api.calculation import router as calculation_router

app.include_router(calculation_router)
# from app.api.trips import router as trips_router
# from app.api.planning import router as planning_router
# from app.api.versions import router as versions_router
# from app.api.simulation import router as simulation_router
