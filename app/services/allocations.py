import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, text
from fastapi import HTTPException
from app.core.config import settings
from app.models.entities import (
    PassengerRequest,
    RouteStop,
    ScheduledBus,
    ScheduledBusSegmentCapacity,
    AdditionalBus,
    Allocation,
    AllocationRequest,
    AllocationSegment,
    BusAssignment,
    AuditLog,
    SystemParameter,
)
from app.algorithms.demand import buses_required, segment_loads, aggregate_segments

_local_eval_lock = threading.Lock()


def _read_params(db) -> tuple[int, int, int]:
    params = {p.key: p.value for p in db.scalars(select(SystemParameter)).all()}
    cap = int(params.get("BUS_CAPACITY", settings.bus_capacity))
    min_demand = int(
        params.get("MIN_ADDITIONAL_DEMAND")
        or params.get("MIN_ADDITIONAL_BUS_DEMAND")
        or settings.min_additional_demand
    )
    wait_window = int(
        params.get("NORMAL_BUS_WAIT_WINDOW_MINUTES", settings.normal_bus_wait_window_minutes)
    )
    return cap, min_demand, wait_window


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _evaluate_demand_locked(db, route_id=None):
    bus_capacity, min_additional_demand, wait_window_minutes = _read_params(db)

    q = select(PassengerRequest).where(PassengerRequest.status == "accepted").with_for_update()
    if route_id is not None:
        q = q.where(PassengerRequest.route_id == route_id)
    requests = db.scalars(q).all()

    grouped: dict[tuple[int, int, int], list[PassengerRequest]] = {}
    for req in requests:
        grouped.setdefault(
            (req.route_id, req.source_station_id, req.destination_station_id), []
        ).append(req)

    now_utc = datetime.now(timezone.utc)
    window_end = now_utc + timedelta(minutes=wait_window_minutes)

    created = []
    for (rid, src, dst), rows in grouped.items():
        pending_rows = []
        demand = 0
        for req in rows:
            allocated = (
                db.scalar(
                    select(func.coalesce(func.sum(AllocationRequest.allocated_passengers), 0)).where(
                        AllocationRequest.request_id == req.id
                    )
                )
                or 0
            )
            remaining = max(0, req.passenger_count - allocated)
            if remaining:
                pending_rows.append((req, remaining))
                demand += remaining
        if not demand:
            continue

        stops = db.scalars(
            select(RouteStop).where(RouteStop.route_id == rid).order_by(RouteStop.stop_order)
        ).all()
        sequence = [s.station_id for s in stops]
        if src not in sequence or dst not in sequence:
            raise HTTPException(409, "Missing route-stop data for this OD pair.")

        start_idx = sequence.index(src)
        end_idx = sequence.index(dst)
        step = 1 if end_idx > start_idx else -1
        traversed_orders = {
            min(i, i + step) for i in range(start_idx, end_idx, step)
        }

        # Check scheduled buses departing within the wait window on this route.
        scheduled_candidates = db.scalars(
            select(ScheduledBus).where(
                ScheduledBus.route_id == rid,
                ScheduledBus.status == "scheduled",
            )
        ).all()
        normal = 0
        for sb in scheduled_candidates:
            dep_at = _as_utc(sb.departure_at)
            if not (now_utc <= dep_at <= window_end):
                continue
            caps = db.scalars(
                select(ScheduledBusSegmentCapacity).where(
                    ScheduledBusSegmentCapacity.scheduled_bus_id == sb.id
                )
            ).all()
            if not caps:
                continue
            cap_by_order = {c.segment_order: c.available_seats for c in caps}
            if all(seg in cap_by_order for seg in traversed_orders):
                normal += min(cap_by_order[seg] for seg in traversed_orders)

        normal = min(demand, normal)
        eligible = max(0, demand - normal)
        needed = buses_required(eligible, bus_capacity, min_additional_demand)
        if needed == 0:
            # Do not persist empty zero-bus allocations repeatedly.
            continue

        allocation = Allocation(
            route_id=rid,
            source_station_id=src,
            destination_station_id=dst,
            requested_passengers=demand,
            normal_bus_covered=normal,
            additional_bus_required=needed,
            additional_bus_assigned=0,
            pending_passengers=eligible,
            status="pending",
        )
        db.add(allocation)
        db.flush()

        # Link all eligible passengers up to needed * capacity (remaining stay pending for future runs)
        allocated_capacity = min(eligible, needed * bus_capacity)
        link_remaining = allocated_capacity
        for req, remaining in pending_rows:
            amount = min(remaining, link_remaining)
            if amount:
                db.add(
                    AllocationRequest(
                        allocation_id=allocation.id,
                        request_id=req.id,
                        allocated_passengers=amount,
                    )
                )
                link_remaining -= amount
            if link_remaining == 0:
                break

        for idx, (a, b, n) in enumerate(segment_loads(sequence, src, dst, allocated_capacity)):
            db.add(
                AllocationSegment(
                    allocation_id=allocation.id,
                    segment_order=idx,
                    from_station_id=a,
                    to_station_id=b,
                    passenger_count=n,
                )
            )
        db.add(
            AuditLog(
                entity_type="allocation",
                entity_id=str(allocation.id),
                action="evaluated",
                details=f"eligible={eligible}; required_buses={needed}",
            )
        )
        created.append(allocation)

    db.commit()
    for alloc in created:
        db.refresh(alloc)
    return created


def evaluate_demand(db, route_id=None):
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        # One global transaction lock makes simultaneous evaluation runs serialize.
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('bus-demand-evaluation', 0))"))
        return _evaluate_demand_locked(db, route_id=route_id)

    with _local_eval_lock:
        return _evaluate_demand_locked(db, route_id=route_id)


def assign_bus(db, allocation_id: int, bus_id: int):
    bus_capacity, _, _ = _read_params(db)
    allocation = db.scalar(select(Allocation).where(Allocation.id == allocation_id).with_for_update())
    bus = db.scalar(select(AdditionalBus).where(AdditionalBus.id == bus_id).with_for_update())
    if not allocation:
        raise HTTPException(404, "Allocation not found.")
    if not bus:
        raise HTTPException(404, "Bus not found.")
    if bus.status != "available":
        raise HTTPException(409, "Bus is not available.")
    if bus.current_station_id != allocation.source_station_id:
        raise HTTPException(409, "Bus is not at departure station.")
    if bus.capacity < bus_capacity:
        raise HTTPException(409, "Bus capacity is insufficient.")
    active = db.scalar(
        select(BusAssignment).where(
            BusAssignment.additional_bus_id == bus_id,
            BusAssignment.status == "assigned",
        )
    )
    if active:
        raise HTTPException(409, "Bus already has an active assignment.")
    if allocation.additional_bus_assigned >= allocation.additional_bus_required:
        raise HTTPException(409, "All required buses are already assigned.")

    db.add(BusAssignment(allocation_id=allocation_id, additional_bus_id=bus_id))
    bus.status = "assigned"
    allocation.additional_bus_assigned += 1
    allocation.pending_passengers = max(0, allocation.pending_passengers - bus.capacity)
    allocation.status = (
        "assigned"
        if allocation.additional_bus_assigned >= allocation.additional_bus_required
        else "partially_assigned"
    )
    db.add(
        AuditLog(
            entity_type="allocation",
            entity_id=str(allocation_id),
            action="bus_assigned",
            details=f"additional_bus_id={bus_id}; status={allocation.status}",
        )
    )
    db.commit()
    db.refresh(allocation)
    return allocation


def auto_assign_allocation(db, allocation_id: int):
    bus_capacity, _, _ = _read_params(db)
    allocation = db.scalar(select(Allocation).where(Allocation.id == allocation_id).with_for_update())
    if not allocation:
        raise HTTPException(404, "Allocation not found.")

    remaining_needed = max(0, allocation.additional_bus_required - allocation.additional_bus_assigned)
    if remaining_needed == 0:
        return {"allocation": allocation, "assigned_bus_numbers": [], "shortfall": 0}

    candidates = db.scalars(
        select(AdditionalBus)
        .where(
            AdditionalBus.status == "available",
            AdditionalBus.current_station_id == allocation.source_station_id,
            AdditionalBus.capacity >= bus_capacity,
        )
        .order_by(AdditionalBus.id)
        .with_for_update()
    ).all()

    assigned_numbers = []
    for bus in candidates:
        if remaining_needed == 0:
            break
        active = db.scalar(
            select(BusAssignment).where(
                BusAssignment.additional_bus_id == bus.id,
                BusAssignment.status == "assigned",
            )
        )
        if active:
            continue
        db.add(BusAssignment(allocation_id=allocation_id, additional_bus_id=bus.id))
        bus.status = "assigned"
        allocation.additional_bus_assigned += 1
        allocation.pending_passengers = max(0, allocation.pending_passengers - bus.capacity)
        assigned_numbers.append(bus.bus_number)
        remaining_needed -= 1

    if assigned_numbers:
        allocation.status = (
            "assigned"
            if allocation.additional_bus_assigned >= allocation.additional_bus_required
            else "partially_assigned"
        )
        db.add(
            AuditLog(
                entity_type="allocation",
                entity_id=str(allocation_id),
                action="buses_auto_assigned",
                details=f"buses={','.join(assigned_numbers)}; status={allocation.status}",
            )
        )
        db.commit()
        db.refresh(allocation)

    if not assigned_numbers and remaining_needed > 0:
        raise HTTPException(
            409,
            "No available additional bus at the departure station to fulfill this allocation.",
        )

    return {
        "allocation": allocation,
        "assigned_bus_numbers": assigned_numbers,
        "shortfall": remaining_needed,
    }


def compute_segment_loads(db, route_id: int | None = None):
    persisted_q = select(AllocationSegment)
    if route_id is not None:
        persisted_q = persisted_q.join(
            Allocation, Allocation.id == AllocationSegment.allocation_id
        ).where(Allocation.route_id == route_id)
    persisted = db.scalars(persisted_q).all()

    req_q = select(PassengerRequest).where(PassengerRequest.status == "accepted")
    if route_id is not None:
        req_q = req_q.where(PassengerRequest.route_id == route_id)
    accepted_requests = db.scalars(req_q).all()

    od_by_route: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for req in accepted_requests:
        od_by_route[req.route_id].append(
            (req.source_station_id, req.destination_station_id, req.passenger_count)
        )

    live_segments = []
    for rid, od_rows in od_by_route.items():
        stops = db.scalars(
            select(RouteStop).where(RouteStop.route_id == rid).order_by(RouteStop.stop_order)
        ).all()
        seq = [s.station_id for s in stops]
        if not seq:
            continue
        loads = aggregate_segments(seq, od_rows)
        for (from_id, to_id), count in loads.items():
            live_segments.append(
                {
                    "route_id": rid,
                    "from_station_id": from_id,
                    "to_station_id": to_id,
                    "passenger_count": count,
                }
            )

    return {
        "persisted": [
            {
                "allocation_id": s.allocation_id,
                "segment_order": s.segment_order,
                "from_station_id": s.from_station_id,
                "to_station_id": s.to_station_id,
                "passenger_count": s.passenger_count,
            }
            for s in persisted
        ],
        "live": live_segments,
    }
