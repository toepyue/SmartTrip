"""SQLite 连接与会话。

打地基阶段提供可用的 engine / SessionLocal；表模型由 P2 在 models.py 中定义。
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False},  # SQLite 多线程访问需要
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db():
    """FastAPI 依赖：按请求提供数据库会话。"""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
