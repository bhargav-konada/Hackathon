import threading
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, text
from fastapi import HTTPException
from app.models.entities import PassengerRequest, RouteStop, AuditLog, SystemParameter
from app.core.config import settings

_local_request_lock = threading.Lock()


def _get_duplicate_window_minutes(db) -> int:
    param = db.get(SystemParameter, "DUPLICATE_WINDOW_MINUTES")
    if param and param.value.isdigit():
        return int(param.value)
    return settings.duplicate_window_minutes


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_within_window(db, created_at: datetime, minutes: int) -> bool:
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        return bool(
            db.scalar(
                text("SELECT clock_timestamp() < (:created + make_interval(mins => :minutes))"),
                {"created": created_at, "minutes": minutes},
            )
        )
    return datetime.now(timezone.utc) < (_as_utc(created_at) + timedelta(minutes=minutes))


def _create_request_locked(db, person_id: str, payload):
    window_minutes = _get_duplicate_window_minutes(db)
    last = db.scalar(
        select(PassengerRequest)
        .where(
            PassengerRequest.person_id == person_id,
            PassengerRequest.source_station_id == payload.source_station_id,
            PassengerRequest.destination_station_id == payload.destination_station_id,
            PassengerRequest.status != "duplicate",
            PassengerRequest.status != "cancelled",
        )
        .order_by(PassengerRequest.created_at.desc(), PassengerRequest.id.desc())
        .limit(1)
    )
    if last and _is_within_window(db, last.created_at, window_minutes):
        db.add(
            AuditLog(
                actor_id=person_id,
                entity_type="passenger_request",
                entity_id=str(last.id),
                action="duplicate_attempt",
                details="Rejected; timer not reset",
            )
        )
        db.commit()
        raise HTTPException(
            409,
            f"Duplicate: same passenger and directional OD accepted within {window_minutes} minutes.",
        )

    item = PassengerRequest(
        person_id=person_id,
        route_id=payload.route_id,
        source_station_id=payload.source_station_id,
        destination_station_id=payload.destination_station_id,
        passenger_count=payload.passenger_count,
        travel_date=getattr(payload, "travel_date", None),
        travel_time=getattr(payload, "travel_time", None),
        status="accepted",
    )
    db.add(item)
    db.flush()
    db.add(
        AuditLog(
            actor_id=person_id,
            entity_type="passenger_request",
            entity_id=str(item.id),
            action="accepted",
        )
    )
    db.commit()
    db.refresh(item)
    return item


def create_request(db, person_id: str, payload):
    if payload.source_station_id == payload.destination_station_id:
        raise HTTPException(422, "Source and destination must differ.")
    stops = db.scalars(
        select(RouteStop)
        .where(RouteStop.route_id == payload.route_id)
        .order_by(RouteStop.stop_order)
    ).all()
    ids = [s.station_id for s in stops]
    if payload.source_station_id not in ids or payload.destination_station_id not in ids:
        raise HTTPException(422, "Both stations must belong to the selected route.")

    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        # Transaction-level PostgreSQL advisory lock: same person + OD checks serialize.
        key = f"{person_id}:{payload.source_station_id}:{payload.destination_station_id}"
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
        return _create_request_locked(db, person_id, payload)

    with _local_request_lock:
        return _create_request_locked(db, person_id, payload)


def cancel_request(db, request_id: int, person_id: str):
    item = db.scalar(
        select(PassengerRequest).where(PassengerRequest.id == request_id).with_for_update()
    )
    if not item:
        raise HTTPException(404, "Request not found.")
    if item.person_id != person_id:
        raise HTTPException(403, "Forbidden.")
    if item.status != "accepted":
        raise HTTPException(409, "Only accepted requests can be cancelled.")
    item.status = "cancelled"
    db.add(
        AuditLog(
            actor_id=person_id,
            entity_type="passenger_request",
            entity_id=str(item.id),
            action="cancelled",
        )
    )
    db.commit()
    db.refresh(item)
    return item
