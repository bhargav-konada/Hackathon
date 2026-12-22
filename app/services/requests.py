from sqlalchemy import select, text
from fastapi import HTTPException
from app.models.entities import PassengerRequest, RouteStop, AuditLog
from app.core.config import settings

def create_request(db, person_id, payload):
    if payload.source_station_id == payload.destination_station_id:
        raise HTTPException(422, "Source and destination must differ.")
    stops = db.scalars(select(RouteStop).where(RouteStop.route_id == payload.route_id).order_by(RouteStop.stop_order)).all()
    ids = [s.station_id for s in stops]
    if payload.source_station_id not in ids or payload.destination_station_id not in ids:
        raise HTTPException(422, "Both stations must belong to the selected route.")
    # Transaction-level PostgreSQL advisory lock: same person + OD checks serialize.
    key = f"{person_id}:{payload.source_station_id}:{payload.destination_station_id}"
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
    last = db.scalar(select(PassengerRequest).where(
        PassengerRequest.person_id == person_id,
        PassengerRequest.source_station_id == payload.source_station_id,
        PassengerRequest.destination_station_id == payload.destination_station_id,
        PassengerRequest.status != "duplicate"
    ).order_by(PassengerRequest.created_at.desc()).limit(1))
    if last:
        within = db.scalar(text(
            "SELECT clock_timestamp() < (:created + make_interval(mins => :minutes))"
        ), {"created": last.created_at, "minutes": settings.duplicate_window_minutes})
        if within:
            db.add(AuditLog(actor_id=person_id, entity_type="passenger_request", entity_id=str(last.id),
                            action="duplicate_attempt", details="Rejected; timer not reset"))
            db.commit()
            raise HTTPException(409, "Duplicate: same passenger and directional OD accepted within 20 minutes.")
    item = PassengerRequest(person_id=person_id, route_id=payload.route_id,
        source_station_id=payload.source_station_id, destination_station_id=payload.destination_station_id,
        passenger_count=payload.passenger_count, status="accepted")
    db.add(item)
    db.flush()
    db.add(AuditLog(actor_id=person_id, entity_type="passenger_request", entity_id=str(item.id), action="accepted"))
    db.commit()
    db.refresh(item)
    return item

def cancel_request(db, request_id, person_id):
    item = db.scalar(select(PassengerRequest).where(PassengerRequest.id == request_id).with_for_update())
    if not item: raise HTTPException(404, "Request not found.")
    if item.person_id != person_id: raise HTTPException(403, "Forbidden.")
    if item.status != "accepted": raise HTTPException(409, "Only accepted requests can be cancelled.")
    item.status = "cancelled"
    db.add(AuditLog(actor_id=person_id, entity_type="passenger_request", entity_id=str(item.id), action="cancelled"))
    db.commit()
    db.refresh(item)
    return item
