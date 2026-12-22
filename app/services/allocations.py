from sqlalchemy import select, func, text
from fastapi import HTTPException
from app.core.config import settings
from app.models.entities import *
from app.algorithms.demand import buses_required, segment_loads

def evaluate_demand(db, route_id=None):
    # One global transaction lock makes simultaneous evaluation runs serialize.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('bus-demand-evaluation', 0))"))
    q = select(PassengerRequest).where(PassengerRequest.status == "accepted").with_for_update()
    if route_id is not None: q = q.where(PassengerRequest.route_id == route_id)
    requests = db.scalars(q).all()
    grouped = {}
    for req in requests:
        grouped.setdefault((req.route_id, req.source_station_id, req.destination_station_id), []).append(req)
    created = []
    for (rid, src, dst), rows in grouped.items():
        pending_rows, demand = [], 0
        for req in rows:
            allocated = db.scalar(select(func.coalesce(func.sum(AllocationRequest.allocated_passengers), 0))
                                  .where(AllocationRequest.request_id == req.id)) or 0
            remaining = max(0, req.passenger_count - allocated)
            if remaining:
                pending_rows.append((req, remaining))
                demand += remaining
        if not demand: continue
        # Normal-bus capacity is accepted only when per-segment capacity rows exist.
        now_window = db.scalars(select(ScheduledBus).where(
            ScheduledBus.route_id == rid, ScheduledBus.status == "scheduled",
            ScheduledBus.departure_at >= func.now(),
            ScheduledBus.departure_at <= func.now() + text(f"interval '{settings.normal_bus_wait_window_minutes} minutes'")
        )).all()
        normal = 0
        for sb in now_window:
            caps = db.scalars(select(ScheduledBusSegmentCapacity).where(
                ScheduledBusSegmentCapacity.scheduled_bus_id == sb.id)).all()
            if caps: normal += min(c.available_seats for c in caps)
        normal = min(demand, normal)
        eligible = max(0, demand - normal)
        needed = buses_required(eligible, settings.bus_capacity, settings.min_additional_demand)
        stops = db.scalars(select(RouteStop).where(RouteStop.route_id == rid).order_by(RouteStop.stop_order)).all()
        sequence = [s.station_id for s in stops]
        if src not in sequence or dst not in sequence:
            raise HTTPException(409, "Missing route-stop data for this OD pair.")
        allocation = Allocation(route_id=rid, source_station_id=src, destination_station_id=dst,
            requested_passengers=demand, normal_bus_covered=normal, additional_bus_required=needed,
            pending_passengers=eligible, status="pending")
        db.add(allocation); db.flush()
        link_remaining = min(eligible, needed * settings.bus_capacity)
        for req, remaining in pending_rows:
            amount = min(remaining, link_remaining)
            if amount:
                db.add(AllocationRequest(allocation_id=allocation.id, request_id=req.id, allocated_passengers=amount))
                link_remaining -= amount
            if link_remaining == 0: break
        allocated_capacity = min(eligible, needed * settings.bus_capacity)
        for idx, (a, b, n) in enumerate(segment_loads(sequence, src, dst, allocated_capacity)):
            db.add(AllocationSegment(allocation_id=allocation.id, segment_order=idx,
                from_station_id=a, to_station_id=b, passenger_count=n))
        db.add(AuditLog(entity_type="allocation", entity_id=str(allocation.id), action="evaluated",
                        details=f"eligible={eligible}; required_buses={needed}"))
        created.append(allocation)
    db.commit()
    return created

def assign_bus(db, allocation_id, bus_id):
    allocation = db.scalar(select(Allocation).where(Allocation.id == allocation_id).with_for_update())
    bus = db.scalar(select(AdditionalBus).where(AdditionalBus.id == bus_id).with_for_update())
    if not allocation: raise HTTPException(404, "Allocation not found.")
    if not bus: raise HTTPException(404, "Bus not found.")
    if bus.status != "available": raise HTTPException(409, "Bus is not available.")
    if bus.current_station_id != allocation.source_station_id: raise HTTPException(409, "Bus is not at departure station.")
    if bus.capacity < settings.bus_capacity: raise HTTPException(409, "Bus capacity is insufficient.")
    active = db.scalar(select(BusAssignment).where(BusAssignment.additional_bus_id == bus_id, BusAssignment.status == "assigned"))
    if active: raise HTTPException(409, "Bus already has an active assignment.")
    if allocation.additional_bus_assigned >= allocation.additional_bus_required:
        raise HTTPException(409, "All required buses are already assigned.")
    db.add(BusAssignment(allocation_id=allocation_id, additional_bus_id=bus_id))
    bus.status = "assigned"
    allocation.additional_bus_assigned += 1
    allocation.pending_passengers = max(0, allocation.pending_passengers - bus.capacity)
    allocation.status = "assigned"
    db.add(AuditLog(entity_type="allocation", entity_id=str(allocation_id), action="bus_assigned",
                    details=f"additional_bus_id={bus_id}"))
    db.commit(); db.refresh(allocation)
    return allocation
