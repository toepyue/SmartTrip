"""FastAPI 入口。

打地基阶段只挂载健康检查；各业务路由（trips / planning / calculation /
versions / simulation）由 P3 负责填充并在下方 include。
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


# 待 P3 挂载（实现后取消注释并 include 对应 router）：
# from app.api.trips import router as trips_router
# from app.api.planning import router as planning_router
# from app.api.calculation import router as calculation_router
# from app.api.versions import router as versions_router
# from app.api.simulation import router as simulation_router
