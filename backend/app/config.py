"""环境配置与受控时钟、运行边界（Run Envelope）常量。

所有业务数值请从 settings 读取，测试中通过依赖注入覆盖，不要散落魔法数字。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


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

    # ---- LIVE 第三方 API（Ignav 航班 / Hotelbeds 酒店 / 真实汇率）----
    live_enabled: bool = field(
        default_factory=lambda: os.getenv("SMARTTRIP_LIVE", "0").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    live_timeout_seconds: int = 15
    ignav_api_key: str = field(default_factory=lambda: os.getenv("IGNAV_API_KEY", ""))
    ignav_base_url: str = field(
        default_factory=lambda: os.getenv("IGNAV_BASE_URL", "https://ignav.com/api")
    )
    hotelbeds_api_key: str = field(default_factory=lambda: os.getenv("HOTELBEDS_API_KEY", ""))
    hotelbeds_api_secret: str = field(
        default_factory=lambda: os.getenv("HOTELBEDS_API_SECRET", "")
    )
    hotelbeds_base_url: str = field(
        default_factory=lambda: os.getenv("HOTELBEDS_BASE_URL", "https://api.test.hotelbeds.com")
    )
    # 可用性/预订接口走 mTLS 端点；证书为私钥 + 公钥证书（私钥加密需密码）。
    hotelbeds_mtls_base_url: str = field(
        default_factory=lambda: os.getenv(
            "HOTELBEDS_MTLS_BASE_URL", "https://api-mtls.test.hotelbeds.com"
        )
    )
    hotelbeds_client_cert_path: str = field(
        default_factory=lambda: os.getenv("HOTELBEDS_CLIENT_CERT_PATH", "")
    )
    hotelbeds_client_key_path: str = field(
        default_factory=lambda: os.getenv("HOTELBEDS_CLIENT_KEY_PATH", "")
    )
    hotelbeds_client_key_password: str = field(
        default_factory=lambda: os.getenv("HOTELBEDS_CLIENT_KEY_PASSWORD", "")
    )
    fx_live_base_url: str = field(
        default_factory=lambda: os.getenv("FX_LIVE_BASE_URL", "https://api.frankfurter.dev/v1")
    )

    # ---- DeepSeek LLM（可选，OpenAI 兼容接口）----
    deepseek_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", ""))
    deepseek_base_url: str = field(
        default_factory=lambda: os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    )
    deepseek_model: str = field(
        default_factory=lambda: os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    )
    llm_timeout_seconds: int = field(
        default_factory=lambda: int(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
    )

    # ---- 免费开源路线估算（OSM Nominatim + OSRM）----
    nominatim_base_url: str = field(
        default_factory=lambda: os.getenv("NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org")
    )
    osrm_base_url: str = field(
        default_factory=lambda: os.getenv("OSRM_BASE_URL", "https://router.project-osrm.org")
    )
    route_timeout_seconds: int = 6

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
