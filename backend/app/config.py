"""环境配置与受控时钟、运行边界（Run Envelope）常量。

所有业务数值请从 settings 读取，测试中通过依赖注入覆盖，不要散落魔法数字。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    """集中式配置。默认值即 MVP 运行边界。"""

    app_name: str = "SmartTrip"
    # 允许跨域的前端来源（本地联调）
    cors_origins: list[str] = field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    # SQLite 数据库文件（由 P2 的 db.database 使用）
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./smarttrip.db")
    )

    # ---- Run Envelope（SRS 5.5 / NFR-A3）----
    max_external_calls_per_run: int = 12
    max_model_calls_per_run: int = 4
    max_repair_attempts: int = 2
    run_timeout_seconds: int = 90
    max_run_cost_usd: str = "0.10"

    # ---- 证据过期策略（BR-05）----
    ttl_transport_minutes: int = 30
    ttl_lodging_minutes: int = 30
    ttl_route_minutes: int = 60
    ttl_weather_minutes: int = 60
    ttl_fx_hours: int = 24


settings = Settings()
