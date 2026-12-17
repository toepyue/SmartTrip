"""Accounts, trips, and the inputs and evidence behind their versions."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, ForeignKey, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    username: Mapped[str]
    username_key: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]


class LoginSession(Base):
    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[int] = mapped_column(index=True)


class Trip(Base):
    __tablename__ = "trips"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str]
    title_is_custom: Mapped[bool] = mapped_column(default=False, server_default="0")
    raw_goal: Mapped[str | None]
    current_input_version_id: Mapped[str | None]
    current_accepted_version_id: Mapped[str | None]
    model_consent: Mapped[bool] = mapped_column(default=False)
    calendar_consent: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class TripInputVersion(Base):
    __tablename__ = "trip_input_versions"
    __table_args__ = (UniqueConstraint("trip_id", "version_num"),)

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    trip_id: Mapped[str] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"))
    version_num: Mapped[int]
    status: Mapped[str] = mapped_column(default="confirmed")
    raw_goal: Mapped[str | None]
    origin: Mapped[str]
    destination: Mapped[str]
    start_date: Mapped[date]
    end_date: Mapped[date]
    timezone: Mapped[str]
    budget_amount: Mapped[str]
    currency: Mapped[str]
    fixed_events_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    preferences_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class EvidenceSnapshot(Base):
    __tablename__ = "evidence_snapshots"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    trip_id: Mapped[str] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str]
    category: Mapped[str]
    mode: Mapped[str]
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    observed_at: Mapped[str]
    expires_at: Mapped[str]


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    trip_id: Mapped[str] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    input_version_id: Mapped[str] = mapped_column(ForeignKey("trip_input_versions.id"))
    base_version_id: Mapped[str | None] = mapped_column(ForeignKey("itinerary_versions.id"))
    planner_mode: Mapped[str] = mapped_column(default="deterministic_demo")
    status: Mapped[str] = mapped_column(default="Queued")
    external_calls_count: Mapped[int] = mapped_column(default=0)
    model_calls_count: Mapped[int] = mapped_column(default=0)
    repair_attempts: Mapped[int] = mapped_column(default=0)
    estimated_cost_usd: Mapped[str] = mapped_column(default="0.00")
    failure_reason: Mapped[str | None]
    tool_logs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class ItineraryVersion(Base):
    __tablename__ = "itinerary_versions"
    __table_args__ = (
        UniqueConstraint("trip_id", "version_num"),
        UniqueConstraint("trip_id", "idempotency_key"),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    trip_id: Mapped[str] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"))
    version_num: Mapped[int]
    input_version_id: Mapped[str] = mapped_column(ForeignKey("trip_input_versions.id"))
    base_version_id: Mapped[str | None] = mapped_column(ForeignKey("itinerary_versions.id"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("agent_runs.id"), unique=True)
    state: Mapped[str] = mapped_column(default="Candidate")
    validation_status: Mapped[str] = mapped_column(default="Pending")
    items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    validation_report_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence_snapshot_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    idempotency_key: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    accepted_at: Mapped[datetime | None]


class SimulationReceipt(Base):
    __tablename__ = "simulation_receipts"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    trip_id: Mapped[str] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    itinerary_version_id: Mapped[str] = mapped_column(ForeignKey("itinerary_versions.id"))
    action_type: Mapped[str]
    option_source_id: Mapped[str]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    disclosed_amount: Mapped[str]
    currency: Mapped[str]
    actual_charge: Mapped[str] = mapped_column(default="0.00")
    acknowledged: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    trip_id: Mapped[str] = mapped_column(ForeignKey("trips.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    event_type: Mapped[str]
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class AgentSession(Base):
    """Persistent conversational state for the Proactive Agent workflow (Slide 5)."""

    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    trip_id: Mapped[str | None] = mapped_column(ForeignKey("trips.id", ondelete="SET NULL"), index=True)
    language: Mapped[str] = mapped_column(default="zh")
    stage: Mapped[str] = mapped_column(default="collecting")
    model_consent: Mapped[bool] = mapped_column(default=False)
    draft_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    messages_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    last_version_id: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
