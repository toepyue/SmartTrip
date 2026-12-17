"""SQLite 连接与会话。

打地基阶段提供可用的 engine / SessionLocal；表模型由 P2 在 models.py 中定义。
"""
from __future__ import annotations

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


def create_database_engine(url: str) -> Engine:
    database_engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(database_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys = ON")

    return database_engine


def initialize_database(database_engine: Engine) -> None:
    with database_engine.begin() as connection:
        # Serialize the schema upgrade when multiple application workers start together.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(connection)
        columns = {column["name"] for column in inspect(connection).get_columns("trips")}
        if "raw_goal" not in columns:
            connection.exec_driver_sql("ALTER TABLE trips ADD COLUMN raw_goal TEXT")
        if "title_is_custom" not in columns:
            connection.exec_driver_sql("ALTER TABLE trips ADD COLUMN title_is_custom BOOLEAN NOT NULL DEFAULT 0")


engine = create_database_engine(settings.database_url)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db():
    """FastAPI 依赖：按请求提供数据库会话。"""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
