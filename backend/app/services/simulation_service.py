"""模拟交接规则（P4 负责，UC-10）。

只生成本地回执：不预订、不付款、不向任何第三方发送数据，actual_charge 恒为 "0.00"。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import parse_utc
from app.db.models import EvidenceSnapshot, ItineraryVersion, SimulationReceipt
from app.db.repository import lock_owned_trip
from app.services.version_service import api_error, owned_version, utc_text

ACTIONS = {
    "lodging": ("simulate_hotel_selection", "total"),
    "transport": ("simulate_flight_selection", "price"),
}


def _receipt(receipt: SimulationReceipt, version: ItineraryVersion) -> dict[str, Any]:
    return {
        "receipt_id": receipt.id,
        "trip_id": receipt.trip_id,
        "version_id": receipt.itinerary_version_id,
        "version_num": version.version_num,
        "action_type": receipt.action_type,
        "option_source_id": receipt.option_source_id,
        "disclosed_amount": receipt.disclosed_amount,
        "currency": receipt.currency,
        "actual_charge": receipt.actual_charge,
        "mode": "MOCK",
        "external_sharing": "none",
        "acknowledged": receipt.acknowledged,
        "created_at": utc_text(receipt.created_at),
    }


def create_simulation(
    db: Session, user_id: str, trip_id: str, version_id: str, option_source_id: str,
    acknowledged: bool, idempotency_key: str, now: datetime,
) -> tuple[dict[str, Any], bool]:
    trip = lock_owned_trip(db, user_id, trip_id)

    existing = db.scalar(select(SimulationReceipt).where(SimulationReceipt.idempotency_key == idempotency_key))
    if existing is not None:
        db.rollback()
        same = (existing.trip_id, existing.itinerary_version_id, existing.option_source_id) == (trip_id, version_id, option_source_id)
        if not same:
            raise api_error(409, "IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was already used for another simulation.", "Idempotency-Key")
        return _receipt(existing, db.get(ItineraryVersion, existing.itinerary_version_id)), False

    if not acknowledged:
        raise api_error(422, "ACKNOWLEDGEMENT_REQUIRED", "Confirm that you understand this is only a simulation.", "acknowledged")
    version = owned_version(db, trip_id, version_id)
    if version.id != trip.current_accepted_version_id:
        raise api_error(409, "VERSION_NOT_ACCEPTED", "Only your accepted plan can be handed off.", "version_id")

    option = db.scalar(select(EvidenceSnapshot).where(
        EvidenceSnapshot.id.in_(version.evidence_snapshot_ids_json),
        EvidenceSnapshot.source_id == option_source_id,
    ))
    if option is None or option.category not in ACTIONS:
        raise api_error(422, "INVALID_OPTION", "Choose a hotel or flight from this plan.", "option_source_id")
    if option.mode == "LIVE":
        now = datetime.now(timezone.utc)
    if parse_utc(option.expires_at) <= now:
        raise api_error(422, "EVIDENCE_EXPIRED", f"Evidence expired: {option.source_id}. Plan again to refresh it.")

    action_type, amount_key = ACTIONS[option.category]
    amount = option.payload_json.get(amount_key)
    currency = option.payload_json.get("currency")
    if amount is None or currency is None:
        raise api_error(422, "INVALID_OPTION", "This option has no price to disclose.", "option_source_id")

    receipt = SimulationReceipt(
        trip_id=trip_id, itinerary_version_id=version.id, action_type=action_type,
        option_source_id=option.source_id, idempotency_key=idempotency_key,
        disclosed_amount=str(amount), currency=str(currency), actual_charge="0.00", acknowledged=True,
    )
    db.add(receipt)
    db.commit()
    db.refresh(receipt)
    return _receipt(receipt, version), True
