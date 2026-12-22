import re
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.algorithms.demand import buses_required
from app.core.config import settings
from app.core.database import get_db
from app.core.security import require_person_id, hash_secret, verify_secret
from app.models.entities import (
    AdditionalBus,
    Allocation,
    AllocationRequest,
    AllocationSegment,
    AuditLog,
    BusAssignment,
    PassengerRequest,
    Route,
    RouteStop,
    ScheduledBus,
    ScheduledBusSegmentCapacity,
    ServiceHistory,
    Station,
    SystemParameter,
    UserAccount,
)
from app.schemas.api import (
    AssignmentIn,
    AuthOut,
    EvaluationIn,
    ForgotPasswordIn,
    LoginIn,
    RequestCreate,
    RequestOut,
    SignupIn,
)
from app.services.allocations import (
    assign_bus,
    auto_assign_allocation,
    compute_segment_loads,
    evaluate_demand,
)
from app.services.requests import cancel_request, create_request

router = APIRouter()


def _validate_credentials(role: str, identifier: str) -> str:
    ident = identifier.strip()
    if role == "user" and not re.fullmatch(r"[6-9]\d{9}", ident):
        raise HTTPException(422, "Enter a valid 10-digit mobile number.")
    if role == "depot" and not re.fullmatch(r"\d{3,6}", ident):
        raise HTTPException(422, "Depot ID must be 3 to 6 digits.")
    return ident


def _validate_password_strength(password: str) -> None:
    if len(password) < 6 or not re.search(r"\d", password) or not re.search(r"[^A-Za-z0-9\s]", password):
        raise HTTPException(422, "Password needs 6+ characters, 1 number and 1 special character.")


def _find_matching_route_ids(db: Session, source_station_id: int, destination_station_id: int) -> list[int]:
    all_stops = db.scalars(select(RouteStop).order_by(RouteStop.route_id, RouteStop.stop_order)).all()
    by_route: dict[int, list[int]] = {}
    for st in all_stops:
        by_route.setdefault(st.route_id, []).append(st.station_id)
    matches = []
    for rid, seq in by_route.items():
        if source_station_id in seq and destination_station_id in seq:
            matches.append((abs(seq.index(destination_station_id) - seq.index(source_station_id)), rid))
    matches.sort()
    return [rid for _, rid in matches]


def _get_bus_params(db: Session) -> tuple[int, int, int, int]:
    p = {x.key: x.value for x in db.scalars(select(SystemParameter)).all()}
    return (
        int(p.get("BUS_CAPACITY", settings.bus_capacity)),
        int(
            p.get("MIN_ADDITIONAL_DEMAND")
            or p.get("MIN_ADDITIONAL_BUS_DEMAND")
            or settings.min_additional_demand
        ),
        int(p.get("DUPLICATE_WINDOW_MINUTES", settings.duplicate_window_minutes)),
        int(p.get("NORMAL_BUS_WAIT_WINDOW_MINUTES", settings.normal_bus_wait_window_minutes)),
    )


def _serialize_allocation(db: Session, alloc: Allocation, station_map: dict[int, str], route_map: dict[int, str]) -> dict:
    assignments = db.scalars(
        select(BusAssignment).where(
            BusAssignment.allocation_id == alloc.id,
            BusAssignment.status == "assigned",
        )
    ).all()
    bus_ids = [a.additional_bus_id for a in assignments]
    bus_numbers = []
    if bus_ids:
        buses = db.scalars(select(AdditionalBus).where(AdditionalBus.id.in_(bus_ids))).all()
        bus_numbers = [b.bus_number for b in buses]
    return {
        "id": alloc.id,
        "route_id": alloc.route_id,
        "route_code": route_map.get(alloc.route_id, str(alloc.route_id)),
        "source_station_id": alloc.source_station_id,
        "source_name": station_map.get(alloc.source_station_id, str(alloc.source_station_id)),
        "destination_station_id": alloc.destination_station_id,
        "destination_name": station_map.get(alloc.destination_station_id, str(alloc.destination_station_id)),
        "requested_passengers": alloc.requested_passengers,
        "normal_bus_covered": alloc.normal_bus_covered,
        "additional_bus_required": alloc.additional_bus_required,
        "additional_bus_assigned": alloc.additional_bus_assigned,
        "pending_passengers": alloc.pending_passengers,
        "status": alloc.status,
        "assigned_buses": bus_numbers,
        "created_at": alloc.created_at,
    }


@router.get("/config")
def config(db: Session = Depends(get_db)):
    cap, min_demand, dup_win, wait_win = _get_bus_params(db)
    return {
        "bus_capacity": cap,
        "minimum_additional_demand": min_demand,
        "duplicate_window_minutes": dup_win,
        "normal_bus_wait_window_minutes": wait_win,
    }


# ---------- Auth ----------

@router.post("/auth/signup", response_model=AuthOut, status_code=201)
def signup(payload: SignupIn, db: Session = Depends(get_db)):
    ident = _validate_credentials(payload.role, payload.identifier)
    _validate_password_strength(payload.password)
    existing = db.scalar(
        select(UserAccount).where(UserAccount.role == payload.role, UserAccount.identifier == ident)
    )
    if existing:
        raise HTTPException(409, "Account already exists. Please log in.")
    acct = UserAccount(
        role=payload.role,
        identifier=ident,
        password_hash=hash_secret(payload.password),
        security_answer_hash=hash_secret(payload.security_answer.strip().lower()),
    )
    db.add(acct)
    db.commit()
    return AuthOut(role=payload.role, identifier=ident, message="Account created. Please log in.")


@router.post("/auth/login", response_model=AuthOut)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    ident = _validate_credentials(payload.role, payload.identifier)
    acct = db.scalar(
        select(UserAccount).where(UserAccount.role == payload.role, UserAccount.identifier == ident)
    )
    if not acct:
        raise HTTPException(404, "No account found. Please create an account.")
    if not verify_secret(payload.password, acct.password_hash):
        raise HTTPException(401, "Wrong password.")
    return AuthOut(role=acct.role, identifier=acct.identifier, message="Logged in.")


@router.post("/auth/forgot-password", response_model=AuthOut)
def forgot_password(payload: ForgotPasswordIn, db: Session = Depends(get_db)):
    ident = _validate_credentials(payload.role, payload.identifier)
    _validate_password_strength(payload.new_password)
    acct = db.scalar(
        select(UserAccount).where(UserAccount.role == payload.role, UserAccount.identifier == ident)
    )
    if not acct:
        raise HTTPException(404, "No account found for this ID.")
    if not verify_secret(payload.security_answer.strip().lower(), acct.security_answer_hash):
        raise HTTPException(403, "Security answer is wrong.")
    acct.password_hash = hash_secret(payload.new_password)
    db.commit()
    return AuthOut(role=acct.role, identifier=acct.identifier, message="Password changed. Please log in.")


# ---------- Stations & Routes ----------

@router.get("/stations")
def stations(limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    return db.scalars(
        select(Station).where(Station.is_active.is_(True)).order_by(Station.name).limit(limit).offset(offset)
    ).all()


@router.get("/stations/{station_id}")
def station(station_id: int, db: Session = Depends(get_db)):
    x = db.get(Station, station_id)
    if not x:
        raise HTTPException(404, "Station not found.")
    return x


@router.get("/routes")
def routes(db: Session = Depends(get_db)):
    return db.scalars(select(Route).where(Route.is_active.is_(True)).order_by(Route.id)).all()


@router.get("/routes/match")
def match_route(source_station_id: int, destination_station_id: int, db: Session = Depends(get_db)):
    if source_station_id == destination_station_id:
        raise HTTPException(422, "Source and destination must differ.")
    route_ids = _find_matching_route_ids(db, source_station_id, destination_station_id)
    if not route_ids:
        raise HTTPException(404, "No direct route connects those stations.")
    matched = db.scalars(select(Route).where(Route.id.in_(route_ids))).all()
    by_id = {r.id: r for r in matched}
    return [by_id[rid] for rid in route_ids if rid in by_id]


@router.get("/routes/{route_id}")
def route(route_id: int, db: Session = Depends(get_db)):
    x = db.get(Route, route_id)
    if not x:
        raise HTTPException(404, "Route not found.")
    return x


@router.get("/routes/{route_id}/stops")
def route_stops(route_id: int, db: Session = Depends(get_db)):
    return db.scalars(
        select(RouteStop).where(RouteStop.route_id == route_id).order_by(RouteStop.stop_order)
    ).all()


# ---------- Requests ----------

@router.post("/requests", response_model=RequestOut, status_code=201)
def post_request(payload: RequestCreate, person_id: str = Depends(require_person_id), db: Session = Depends(get_db)):
    return create_request(db, person_id, payload)


@router.get("/requests/{request_id}", response_model=RequestOut)
def get_request(request_id: int, person_id: str = Depends(require_person_id), db: Session = Depends(get_db)):
    x = db.get(PassengerRequest, request_id)
    if not x:
        raise HTTPException(404, "Request not found.")
    if x.person_id != person_id:
        raise HTTPException(403, "Forbidden.")
    return x


@router.get("/requests")
def list_requests(
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    person_id: str = Depends(require_person_id),
    db: Session = Depends(get_db),
):
    q = select(PassengerRequest).where(PassengerRequest.person_id == person_id)
    if status:
        q = q.where(PassengerRequest.status == status)
    return db.scalars(q.order_by(PassengerRequest.created_at.desc()).limit(limit).offset(offset)).all()


@router.get("/my-requests")
def my_requests_enriched(person_id: str = Depends(require_person_id), db: Session = Depends(get_db)):
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    reqs = db.scalars(
        select(PassengerRequest)
        .where(PassengerRequest.person_id == person_id)
        .order_by(PassengerRequest.created_at.desc(), PassengerRequest.id.desc())
    ).all()
    items = []
    for req in reqs:
        alloc_links = db.scalars(
            select(AllocationRequest).where(AllocationRequest.request_id == req.id)
        ).all()
        alloc_status = None
        assigned_buses: list[str] = []
        if alloc_links:
            alloc_ids = [link.allocation_id for link in alloc_links]
            allocs = db.scalars(select(Allocation).where(Allocation.id.in_(alloc_ids))).all()
            if any(a.status == "assigned" for a in allocs):
                alloc_status = "assigned"
            elif any(a.status == "partially_assigned" for a in allocs):
                alloc_status = "partially_assigned"
            else:
                alloc_status = "pending"
            assignments = db.scalars(
                select(BusAssignment).where(
                    BusAssignment.allocation_id.in_(alloc_ids),
                    BusAssignment.status == "assigned",
                )
            ).all()
            bus_ids = [a.additional_bus_id for a in assignments]
            if bus_ids:
                assigned_buses = [
                    b.bus_number
                    for b in db.scalars(select(AdditionalBus).where(AdditionalBus.id.in_(bus_ids))).all()
                ]
        items.append(
            {
                "id": req.id,
                "person_id": req.person_id,
                "route_id": req.route_id,
                "route_code": route_map.get(req.route_id, str(req.route_id)),
                "source_station_id": req.source_station_id,
                "source_name": station_map.get(req.source_station_id, str(req.source_station_id)),
                "destination_station_id": req.destination_station_id,
                "destination_name": station_map.get(req.destination_station_id, str(req.destination_station_id)),
                "passenger_count": req.passenger_count,
                "travel_date": req.travel_date,
                "travel_time": req.travel_time,
                "status": req.status,
                "allocation_status": alloc_status,
                "assigned_buses": assigned_buses,
                "created_at": req.created_at,
            }
        )
    return items


@router.post("/requests/{request_id}/cancel", response_model=RequestOut)
def post_cancel(request_id: int, person_id: str = Depends(require_person_id), db: Session = Depends(get_db)):
    return cancel_request(db, request_id, person_id)


# ---------- Demand ----------

@router.get("/demand/summary")
def demand_summary(db: Session = Depends(get_db)):
    rows = db.execute(
        select(PassengerRequest.route_id, func.sum(PassengerRequest.passenger_count))
        .where(PassengerRequest.status == "accepted")
        .group_by(PassengerRequest.route_id)
    ).all()
    return [{"route_id": a, "passengers": b} for a, b in rows]


@router.get("/demand/by-route")
def demand_by_route(db: Session = Depends(get_db)):
    return demand_summary(db)


@router.get("/demand/by-destination")
def demand_by_destination(db: Session = Depends(get_db)):
    rows = db.execute(
        select(
            PassengerRequest.route_id,
            PassengerRequest.source_station_id,
            PassengerRequest.destination_station_id,
            func.sum(PassengerRequest.passenger_count),
        )
        .where(PassengerRequest.status == "accepted")
        .group_by(
            PassengerRequest.route_id,
            PassengerRequest.source_station_id,
            PassengerRequest.destination_station_id,
        )
    ).all()
    return [
        {
            "route_id": a,
            "source_station_id": b,
            "destination_station_id": c,
            "passengers": d,
        }
        for a, b, c, d in rows
    ]


@router.get("/demand/by-segment")
def demand_by_segment(route_id: int | None = None, db: Session = Depends(get_db)):
    data = compute_segment_loads(db, route_id=route_id)
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    alloc_route_map = {a.id: a.route_id for a in db.scalars(select(Allocation)).all()}
    for item in data["live"]:
        item["route_code"] = route_map.get(item["route_id"], str(item["route_id"]))
        item["from_name"] = station_map.get(item["from_station_id"], str(item["from_station_id"]))
        item["to_name"] = station_map.get(item["to_station_id"], str(item["to_station_id"]))
    for item in data["persisted"]:
        rid = alloc_route_map.get(item["allocation_id"])
        item["route_id"] = rid
        item["route_code"] = route_map.get(rid, str(rid)) if rid is not None else ""
        item["from_name"] = station_map.get(item["from_station_id"], str(item["from_station_id"]))
        item["to_name"] = station_map.get(item["to_station_id"], str(item["to_station_id"]))
    return data


@router.post("/demand/evaluate")
def demand_evaluate(payload: EvaluationIn, db: Session = Depends(get_db)):
    return evaluate_demand(db, payload.route_id)


# ---------- Buses ----------

@router.get("/scheduled-buses")
def scheduled_buses(db: Session = Depends(get_db)):
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    buses = db.scalars(select(ScheduledBus).order_by(ScheduledBus.departure_at)).all()
    out = []
    for b in buses:
        segs = db.scalars(
            select(ScheduledBusSegmentCapacity).where(
                ScheduledBusSegmentCapacity.scheduled_bus_id == b.id
            )
        ).all()
        min_seats = min((s.available_seats for s in segs), default=0)
        out.append(
            {
                "id": b.id,
                "route_id": b.route_id,
                "route_code": route_map.get(b.route_id, str(b.route_id)),
                "departure_station_id": b.departure_station_id,
                "departure_station_name": station_map.get(b.departure_station_id, str(b.departure_station_id)),
                "destination_station_id": b.destination_station_id,
                "destination_station_name": station_map.get(b.destination_station_id, str(b.destination_station_id)),
                "departure_at": b.departure_at,
                "status": b.status,
                "min_available_seats": min_seats,
                "segment_count": len(segs),
            }
        )
    return out


@router.get("/scheduled-buses/availability")
def scheduled_availability(route_id: int, db: Session = Depends(get_db)):
    buses = db.scalars(
        select(ScheduledBus).where(ScheduledBus.route_id == route_id, ScheduledBus.status == "scheduled")
    ).all()
    result = []
    for b in buses:
        segs = db.scalars(
            select(ScheduledBusSegmentCapacity)
            .where(ScheduledBusSegmentCapacity.scheduled_bus_id == b.id)
            .order_by(ScheduledBusSegmentCapacity.segment_order)
        ).all()
        result.append(
            {
                "bus_id": b.id,
                "departure_station_id": b.departure_station_id,
                "destination_station_id": b.destination_station_id,
                "departure_at": b.departure_at,
                "segments": [
                    {"segment_order": s.segment_order, "available_seats": s.available_seats}
                    for s in segs
                ],
            }
        )
    return result


@router.get("/additional-buses")
def additional_buses(db: Session = Depends(get_db)):
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    buses = db.scalars(select(AdditionalBus).order_by(AdditionalBus.id)).all()
    return [
        {
            "id": b.id,
            "bus_number": b.bus_number,
            "capacity": b.capacity,
            "current_station_id": b.current_station_id,
            "current_station_name": station_map.get(b.current_station_id, str(b.current_station_id)),
            "status": b.status,
        }
        for b in buses
    ]


# ---------- Allocations ----------

@router.get("/allocations")
def allocations(db: Session = Depends(get_db)):
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    rows = db.scalars(select(Allocation).order_by(Allocation.created_at.desc(), Allocation.id.desc())).all()
    return [_serialize_allocation(db, a, station_map, route_map) for a in rows]


@router.get("/allocations/{allocation_id}")
def get_allocation(allocation_id: int, db: Session = Depends(get_db)):
    x = db.get(Allocation, allocation_id)
    if not x:
        raise HTTPException(404, "Allocation not found.")
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    return _serialize_allocation(db, x, station_map, route_map)


@router.get("/allocations/{allocation_id}/segments")
def get_allocation_segments(allocation_id: int, db: Session = Depends(get_db)):
    x = db.get(Allocation, allocation_id)
    if not x:
        raise HTTPException(404, "Allocation not found.")
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    segs = db.scalars(
        select(AllocationSegment)
        .where(AllocationSegment.allocation_id == allocation_id)
        .order_by(AllocationSegment.segment_order)
    ).all()
    return [
        {
            "segment_order": s.segment_order,
            "from_station_id": s.from_station_id,
            "from_name": station_map.get(s.from_station_id, str(s.from_station_id)),
            "to_station_id": s.to_station_id,
            "to_name": station_map.get(s.to_station_id, str(s.to_station_id)),
            "passenger_count": s.passenger_count,
        }
        for s in segs
    ]


@router.post("/allocations/evaluate")
def allocation_evaluate(payload: EvaluationIn, db: Session = Depends(get_db)):
    return evaluate_demand(db, payload.route_id)


@router.post("/allocations/{allocation_id}/assign-bus")
def allocation_assign(allocation_id: int, payload: AssignmentIn, db: Session = Depends(get_db)):
    return assign_bus(db, allocation_id, payload.additional_bus_id)


@router.post("/allocations/{allocation_id}/auto-assign")
def allocation_auto_assign(allocation_id: int, db: Session = Depends(get_db)):
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    result = auto_assign_allocation(db, allocation_id)
    return {
        "allocation": _serialize_allocation(db, result["allocation"], station_map, route_map),
        "assigned_bus_numbers": result["assigned_bus_numbers"],
        "shortfall": result["shortfall"],
    }


class DispatchOdIn(BaseModel):
    route_id: int
    source_station_id: int
    destination_station_id: int


@router.post("/depot/dispatch-od")
def depot_dispatch_od(payload: DispatchOdIn, db: Session = Depends(get_db)):
    """Evaluate pending demand on a route and auto-assign available buses for the requested OD."""
    evaluate_demand(db, payload.route_id)
    open_allocs = db.scalars(
        select(Allocation)
        .where(
            Allocation.route_id == payload.route_id,
            Allocation.source_station_id == payload.source_station_id,
            Allocation.destination_station_id == payload.destination_station_id,
            Allocation.status.in_(["pending", "partially_assigned"]),
            Allocation.additional_bus_required > Allocation.additional_bus_assigned,
        )
        .order_by(Allocation.id)
    ).all()
    if not open_allocs:
        raise HTTPException(
            409,
            "No pending allocation meets the minimum passenger threshold for this OD pair.",
        )
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    dispatched = []
    assigned_buses = []
    shortfall = 0
    for alloc in open_allocs:
        res = auto_assign_allocation(db, alloc.id)
        dispatched.append(_serialize_allocation(db, res["allocation"], station_map, route_map))
        assigned_buses.extend(res["assigned_bus_numbers"])
        shortfall += res["shortfall"]
    return {
        "allocations": dispatched,
        "assigned_bus_numbers": assigned_buses,
        "shortfall": shortfall,
    }


@router.get("/depot/overview")
def depot_overview(db: Session = Depends(get_db)):
    cap, min_demand, _, _ = _get_bus_params(db)
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}

    accepted_reqs = db.scalars(
        select(PassengerRequest)
        .where(PassengerRequest.status == "accepted")
        .order_by(PassengerRequest.created_at.desc(), PassengerRequest.id.desc())
    ).all()

    # Map request_id -> allocated passenger count and allocation status
    alloc_rows = db.scalars(select(Allocation).order_by(Allocation.created_at.desc(), Allocation.id.desc())).all()
    alloc_by_id = {a.id: a for a in alloc_rows}
    all_links = db.scalars(select(AllocationRequest)).all()
    allocated_by_req: dict[int, int] = {}
    status_by_req: dict[int, str] = {}
    for link in all_links:
        allocated_by_req[link.request_id] = allocated_by_req.get(link.request_id, 0) + link.allocated_passengers
        a = alloc_by_id.get(link.allocation_id)
        if a and (status_by_req.get(link.request_id) != "assigned"):
            status_by_req[link.request_id] = a.status

    # Group unallocated demand by OD
    od_groups: dict[tuple[int, int, int], dict] = {}
    for req in accepted_reqs:
        allocated = allocated_by_req.get(req.id, 0)
        unallocated = max(0, req.passenger_count - allocated)
        if unallocated == 0:
            continue
        key = (req.route_id, req.source_station_id, req.destination_station_id)
        if key not in od_groups:
            od_groups[key] = {
                "route_id": req.route_id,
                "route_code": route_map.get(req.route_id, str(req.route_id)),
                "source_station_id": req.source_station_id,
                "source_name": station_map.get(req.source_station_id, str(req.source_station_id)),
                "destination_station_id": req.destination_station_id,
                "destination_name": station_map.get(req.destination_station_id, str(req.destination_station_id)),
                "waiting_passengers": 0,
                "request_count": 0,
                "travel_date": req.travel_date,
                "travel_time": req.travel_time,
                "buses_needed": 0,
                "status": "Waiting",
            }
        od_groups[key]["waiting_passengers"] += unallocated
        od_groups[key]["request_count"] += 1

    waiting_rows = []
    for g in od_groups.values():
        g["buses_needed"] = buses_required(g["waiting_passengers"], cap, min_demand)
        g["status"] = "Bus Needed" if g["buses_needed"] > 0 else "Waiting"
        waiting_rows.append(g)
    waiting_rows.sort(key=lambda x: (-x["buses_needed"], -x["waiting_passengers"]))

    serialized_allocs = [_serialize_allocation(db, a, station_map, route_map) for a in alloc_rows]
    available_buses = db.scalars(
        select(AdditionalBus).where(AdditionalBus.status == "available")
    ).all()

    alerts = []
    for g in waiting_rows:
        if g["buses_needed"] > 0:
            alerts.append(
                {
                    "type": "demand",
                    "route_id": g["route_id"],
                    "source_station_id": g["source_station_id"],
                    "destination_station_id": g["destination_station_id"],
                    "source_name": g["source_name"],
                    "destination_name": g["destination_name"],
                    "passengers": g["waiting_passengers"],
                    "buses_needed": g["buses_needed"],
                    "message": (
                        f"Allocate {g['buses_needed']} bus(es) to {g['source_name']} to "
                        f"{g['destination_name']}: {g['waiting_passengers']} unallocated passengers"
                    ),
                }
            )
    for a in serialized_allocs:
        if a["status"] in ("pending", "partially_assigned") and a["additional_bus_required"] > a["additional_bus_assigned"]:
            shortfall = a["additional_bus_required"] - a["additional_bus_assigned"]
            alerts.append(
                {
                    "type": "allocation",
                    "allocation_id": a["id"],
                    "route_id": a["route_id"],
                    "source_station_id": a["source_station_id"],
                    "destination_station_id": a["destination_station_id"],
                    "source_name": a["source_name"],
                    "destination_name": a["destination_name"],
                    "passengers": a["pending_passengers"],
                    "buses_needed": shortfall,
                    "message": (
                        f"Allocation #{a['id']} ({a['source_name']} to {a['destination_name']}): "
                        f"{shortfall} bus(es) still needed"
                    ),
                }
            )

    request_items = [
        {
            "id": r.id,
            "person_id": r.person_id,
            "route_id": r.route_id,
            "source_name": station_map.get(r.source_station_id, str(r.source_station_id)),
            "destination_name": station_map.get(r.destination_station_id, str(r.destination_station_id)),
            "passenger_count": r.passenger_count,
            "travel_date": r.travel_date,
            "travel_time": r.travel_time,
            "status": status_by_req.get(r.id, r.status),
            "created_at": r.created_at,
        }
        for r in accepted_reqs[:200]
    ]

    total_waiting_passengers = sum(g["waiting_passengers"] for g in waiting_rows)
    routes_needing_bus = sum(1 for g in waiting_rows if g["buses_needed"] > 0) + sum(
        1 for a in serialized_allocs if a["status"] in ("pending", "partially_assigned")
    )

    return {
        "config": {"bus_capacity": cap, "minimum_additional_demand": min_demand},
        "stats": {
            "total_requests": len(accepted_reqs),
            "waiting_passengers": total_waiting_passengers,
            "routes_needing_bus": routes_needing_bus,
            "available_buses": len(available_buses),
        },
        "demand_groups": waiting_rows,
        "allocations": serialized_allocs,
        "alerts": alerts,
        "requests": request_items,
    }


@router.post("/allocations/{allocation_id}/mark-served")
def mark_served(allocation_id: int, db: Session = Depends(get_db)):
    raise HTTPException(
        501,
        "Service completion workflow requires per-trip passenger boarding confirmation; assignment alone is not service.",
    )


@router.get("/service/history")
def service_history(db: Session = Depends(get_db)):
    return db.scalars(select(ServiceHistory).order_by(ServiceHistory.created_at.desc()).limit(200)).all()


# ---------- Demo loader ----------

@router.post("/demo/load")
def load_demo_data(db: Session = Depends(get_db)):
    """Load SmartBus demo requests (26 HYD->VJA, 30 HYD->WGL, 80 HYD->KRM) into the database."""
    station_by_name = {s.name: s for s in db.scalars(select(Station)).all()}
    hyd = station_by_name.get("Hyderabad")
    if not hyd:
        raise HTTPException(500, "Stations are not seeded.")

    # Remove previous demo requests, demo allocations, and free buses assigned only to demo allocations
    demo_req_ids = list(
        db.scalars(select(PassengerRequest.id).where(PassengerRequest.person_id.like("demo-%"))).all()
    )
    if demo_req_ids:
        demo_alloc_ids = list(
            set(
                db.scalars(
                    select(AllocationRequest.allocation_id).where(
                        AllocationRequest.request_id.in_(demo_req_ids)
                    )
                ).all()
            )
        )
        if demo_alloc_ids:
            # Release buses assigned to those demo allocations
            bus_assigns = db.scalars(
                select(BusAssignment).where(BusAssignment.allocation_id.in_(demo_alloc_ids))
            ).all()
            for ba in bus_assigns:
                bus = db.get(AdditionalBus, ba.additional_bus_id)
                if bus:
                    bus.status = "available"
                db.delete(ba)
            db.flush()
            for seg in db.scalars(
                select(AllocationSegment).where(AllocationSegment.allocation_id.in_(demo_alloc_ids))
            ).all():
                db.delete(seg)
            for link in db.scalars(
                select(AllocationRequest).where(AllocationRequest.allocation_id.in_(demo_alloc_ids))
            ).all():
                db.delete(link)
            for alloc in db.scalars(
                select(Allocation).where(Allocation.id.in_(demo_alloc_ids))
            ).all():
                db.delete(alloc)
            db.flush()
        for req in db.scalars(
            select(PassengerRequest).where(PassengerRequest.id.in_(demo_req_ids))
        ).all():
            db.delete(req)
        db.flush()

    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d")
    scenarios = [("Vijayawada", 26), ("Warangal", 30), ("Karimnagar", 80)]
    created_total = 0
    for dest_name, count in scenarios:
        dest = station_by_name.get(dest_name)
        if not dest:
            continue
        matched_routes = _find_matching_route_ids(db, hyd.id, dest.id)
        if not matched_routes:
            continue
        rid = matched_routes[0]
        for i in range(1, count + 1):
            db.add(
                PassengerRequest(
                    person_id=f"demo-{dest_name.lower()}-{i}",
                    route_id=rid,
                    source_station_id=hyd.id,
                    destination_station_id=dest.id,
                    passenger_count=1,
                    travel_date=tomorrow,
                    travel_time="08:00",
                    status="accepted",
                )
            )
            created_total += 1

    db.add(
        AuditLog(
            actor_id="demo",
            entity_type="system",
            entity_id="demo-load",
            action="loaded",
            details=f"Loaded {created_total} demo passenger requests",
        )
    )
    db.commit()
    return {"loaded_requests": created_total, "scenarios": {"Vijayawada": 26, "Warangal": 30, "Karimnagar": 80}}


class SimulateDemandIn(BaseModel):
    route_id: int
    source_station_id: int
    destination_station_id: int
    travel_date: str | None = None
    travel_time: str | None = None


@router.post("/demo/simulate-and-allocate")
def simulate_and_allocate(payload: SimulateDemandIn, db: Session = Depends(get_db)):
    """Top up demand to minimum threshold with demo passengers, evaluate, and auto-assign a bus."""
    _, min_demand, _, _ = _get_bus_params(db)
    existing_count = (
        db.scalar(
            select(func.coalesce(func.sum(PassengerRequest.passenger_count), 0)).where(
                PassengerRequest.route_id == payload.route_id,
                PassengerRequest.source_station_id == payload.source_station_id,
                PassengerRequest.destination_station_id == payload.destination_station_id,
                PassengerRequest.status == "accepted",
            )
        )
        or 0
    )
    to_add = max(0, min_demand - int(existing_count))
    stamp = int(datetime.now(timezone.utc).timestamp())
    for i in range(1, to_add + 1):
        db.add(
            PassengerRequest(
                person_id=f"demo-sim-{stamp}-{i}",
                route_id=payload.route_id,
                source_station_id=payload.source_station_id,
                destination_station_id=payload.destination_station_id,
                passenger_count=1,
                travel_date=payload.travel_date,
                travel_time=payload.travel_time,
                status="accepted",
            )
        )
    db.commit()

    evaluate_demand(db, payload.route_id)
    allocs = db.scalars(
        select(Allocation)
        .where(
            Allocation.route_id == payload.route_id,
            Allocation.source_station_id == payload.source_station_id,
            Allocation.destination_station_id == payload.destination_station_id,
            Allocation.status.in_(["pending", "partially_assigned"]),
            Allocation.additional_bus_required > Allocation.additional_bus_assigned,
        )
        .order_by(Allocation.id.desc())
    ).all()
    if not allocs:
        raise HTTPException(409, "No open allocation was produced for this OD pair.")

    target = allocs[0]
    # Ensure a spare demo bus exists at this departure station if fleet is empty there
    avail = db.scalar(
        select(AdditionalBus).where(
            AdditionalBus.status == "available",
            AdditionalBus.current_station_id == payload.source_station_id,
        )
    )
    if not avail:
        bus = AdditionalBus(
            bus_number=f"DEMO-{stamp % 10000:04d}",
            capacity=settings.bus_capacity,
            current_station_id=payload.source_station_id,
            status="available",
        )
        db.add(bus)
        db.commit()

    res = auto_assign_allocation(db, target.id)
    station_map = {s.id: s.name for s in db.scalars(select(Station)).all()}
    route_map = {r.id: r.code for r in db.scalars(select(Route)).all()}
    return {
        "added_demo_passengers": to_add,
        "allocation": _serialize_allocation(db, res["allocation"], station_map, route_map),
        "assigned_bus_numbers": res["assigned_bus_numbers"],
    }
