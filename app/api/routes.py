from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import require_person_id
from app.models.entities import *
from app.schemas.api import RequestCreate, RequestOut, EvaluationIn, AssignmentIn
from app.services.requests import create_request, cancel_request
from app.services.allocations import evaluate_demand, assign_bus

router = APIRouter()

@router.get("/config")
def config(db: Session = Depends(get_db)):
    p = {x.key:x.value for x in db.scalars(select(SystemParameter)).all()}
    return {"bus_capacity":int(p.get("BUS_CAPACITY",50)), "minimum_additional_demand":int(p.get("MIN_ADDITIONAL_BUS_DEMAND",25)),
            "duplicate_window_minutes":int(p.get("DUPLICATE_WINDOW_MINUTES",20)),
            "normal_bus_wait_window_minutes":int(p.get("NORMAL_BUS_WAIT_WINDOW_MINUTES",15))}

@router.get("/stations")
def stations(limit:int=Query(50,ge=1,le=200), offset:int=Query(0,ge=0), db:Session=Depends(get_db)):
    return db.scalars(select(Station).where(Station.is_active.is_(True)).limit(limit).offset(offset)).all()

@router.get("/stations/{station_id}")
def station(station_id:int, db:Session=Depends(get_db)):
    x=db.get(Station,station_id)
    if not x: raise HTTPException(404,"Station not found.")
    return x

@router.get("/routes")
def routes(db:Session=Depends(get_db)):
    return db.scalars(select(Route).where(Route.is_active.is_(True))).all()

@router.get("/routes/{route_id}")
def route(route_id:int, db:Session=Depends(get_db)):
    x=db.get(Route,route_id)
    if not x: raise HTTPException(404,"Route not found.")
    return x

@router.get("/routes/{route_id}/stops")
def route_stops(route_id:int, db:Session=Depends(get_db)):
    return db.scalars(select(RouteStop).where(RouteStop.route_id==route_id).order_by(RouteStop.stop_order)).all()

@router.post("/requests",response_model=RequestOut,status_code=201)
def post_request(payload:RequestCreate, person_id:str=Depends(require_person_id), db:Session=Depends(get_db)):
    return create_request(db,person_id,payload)

@router.get("/requests/{request_id}",response_model=RequestOut)
def get_request(request_id:int, person_id:str=Depends(require_person_id), db:Session=Depends(get_db)):
    x=db.get(PassengerRequest,request_id)
    if not x: raise HTTPException(404,"Request not found.")
    if x.person_id!=person_id: raise HTTPException(403,"Forbidden.")
    return x

@router.get("/requests")
def list_requests(status:str|None=None, limit:int=Query(50,ge=1,le=200), offset:int=Query(0,ge=0),
                  person_id:str=Depends(require_person_id), db:Session=Depends(get_db)):
    q=select(PassengerRequest).where(PassengerRequest.person_id==person_id)
    if status: q=q.where(PassengerRequest.status==status)
    return db.scalars(q.limit(limit).offset(offset)).all()

@router.post("/requests/{request_id}/cancel",response_model=RequestOut)
def post_cancel(request_id:int, person_id:str=Depends(require_person_id), db:Session=Depends(get_db)):
    return cancel_request(db,request_id,person_id)

@router.get("/demand/summary")
def demand_summary(db:Session=Depends(get_db)):
    rows=db.execute(select(PassengerRequest.route_id,func.sum(PassengerRequest.passenger_count))
        .where(PassengerRequest.status=="accepted").group_by(PassengerRequest.route_id)).all()
    return [{"route_id":a,"passengers":b} for a,b in rows]

@router.get("/demand/by-route")
def demand_by_route(db:Session=Depends(get_db)):
    return demand_summary(db)

@router.get("/demand/by-destination")
def demand_by_destination(db:Session=Depends(get_db)):
    rows=db.execute(select(PassengerRequest.route_id,PassengerRequest.source_station_id,PassengerRequest.destination_station_id,
        func.sum(PassengerRequest.passenger_count)).where(PassengerRequest.status=="accepted")
        .group_by(PassengerRequest.route_id,PassengerRequest.source_station_id,PassengerRequest.destination_station_id)).all()
    return [{"route_id":a,"source_station_id":b,"destination_station_id":c,"passengers":d} for a,b,c,d in rows]

@router.get("/demand/by-segment")
def demand_by_segment(db:Session=Depends(get_db)):
    return {"detail":"Segment loads are persisted in allocation_segments during evaluation."}

@router.post("/demand/evaluate")
def demand_evaluate(payload:EvaluationIn, db:Session=Depends(get_db)):
    return evaluate_demand(db,payload.route_id)

@router.get("/scheduled-buses")
def scheduled_buses(db:Session=Depends(get_db)):
    return db.scalars(select(ScheduledBus)).all()

@router.get("/scheduled-buses/availability")
def scheduled_availability(route_id:int, db:Session=Depends(get_db)):
    buses=db.scalars(select(ScheduledBus).where(ScheduledBus.route_id==route_id, ScheduledBus.status=="scheduled")).all()
    return [{"bus_id":b.id,"departure_at":b.departure_at,"segments":db.scalars(
        select(ScheduledBusSegmentCapacity).where(ScheduledBusSegmentCapacity.scheduled_bus_id==b.id)).all()} for b in buses]

@router.get("/additional-buses")
def additional_buses(db:Session=Depends(get_db)):
    return db.scalars(select(AdditionalBus)).all()

@router.get("/allocations")
def allocations(db:Session=Depends(get_db)):
    return db.scalars(select(Allocation).order_by(Allocation.created_at.desc())).all()

@router.get("/allocations/{allocation_id}")
def get_allocation(allocation_id:int, db:Session=Depends(get_db)):
    x=db.get(Allocation,allocation_id)
    if not x: raise HTTPException(404,"Allocation not found.")
    return x

@router.post("/allocations/evaluate")
def allocation_evaluate(payload:EvaluationIn, db:Session=Depends(get_db)):
    return evaluate_demand(db,payload.route_id)

@router.post("/allocations/{allocation_id}/assign-bus")
def allocation_assign(allocation_id:int,payload:AssignmentIn,db:Session=Depends(get_db)):
    return assign_bus(db,allocation_id,payload.additional_bus_id)

@router.post("/allocations/{allocation_id}/mark-served")
def mark_served(allocation_id:int, db:Session=Depends(get_db)):
    raise HTTPException(501,"Service completion workflow requires per-trip passenger boarding confirmation; assignment alone is not service.")

@router.get("/service/history")
def service_history(db:Session=Depends(get_db)):
    return db.scalars(select(ServiceHistory).order_by(ServiceHistory.created_at.desc()).limit(200)).all()
