import re
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.security import hash_secret
from app.models.entities import (
    Station,
    Route,
    RouteStop,
    SystemParameter,
    AdditionalBus,
    ScheduledBus,
    ScheduledBusSegmentCapacity,
    UserAccount,
)

STATION_NAMES = [
    "Visakhapatnam", "Anakapalli", "Gajuwaka", "Pendurthi", "Bheemunipatnam",
    "Anandapuram", "Madhurawada", "Simhachalam", "Sabbavaram", "Kothavalasa",
    "Tagarapuvalasa", "Padmanabham", "Parawada", "Atchutapuram", "Yelamanchili",
    "Nakkapalli", "Payakaraopeta", "S. Rayavaram", "Chodavaram", "K. Kotapadu",
    "Devarapalli", "Madugula", "Narsipatnam", "Paderu", "Araku Valley",
    "Vizianagaram", "Bhogapuram", "Srikakulam", "Tuni", "Amaravati",
    "Eluru", "Ongole", "Kadapa", "Chittoor", "Machilipatnam",
    "Bhimavaram", "Hyderabad", "Secunderabad", "Vijayawada", "Warangal",
    "Karimnagar", "Nizamabad", "Khammam", "Nalgonda", "Mahabubnagar",
    "Adilabad", "Siddipet", "Suryapet", "Guntur", "Tirupati",
    "Kurnool", "Nellore", "Rajahmundry", "Kakinada", "Anantapur",
    "Bengaluru", "Chennai",
]

CORRIDOR_ROUTES = [
    (
        "R1-HYD-MAA",
        "Hyderabad - Vijayawada - Chennai Express Corridor",
        ["Hyderabad", "Vijayawada", "Guntur", "Ongole", "Nellore", "Tirupati", "Chittoor", "Chennai"],
    ),
    (
        "R2-HYD-ADB",
        "Hyderabad - Warangal - Karimnagar - Adilabad Corridor",
        ["Hyderabad", "Secunderabad", "Warangal", "Karimnagar", "Siddipet", "Nizamabad", "Adilabad"],
    ),
    (
        "R3-HYD-VTZ",
        "Hyderabad - Vijayawada - Rajahmundry - Visakhapatnam Corridor",
        ["Hyderabad", "Suryapet", "Khammam", "Vijayawada", "Eluru", "Rajahmundry", "Kakinada", "Tuni", "Anakapalli", "Visakhapatnam"],
    ),
    (
        "R4-VTZ-ARK",
        "Visakhapatnam - Araku Valley - Narsipatnam Corridor",
        ["Visakhapatnam", "Gajuwaka", "Pendurthi", "Simhachalam", "Kothavalasa", "Araku Valley", "Paderu", "Chodavaram", "Madugula", "Narsipatnam"],
    ),
    (
        "R5-VTZ-SKL",
        "Visakhapatnam - Bheemunipatnam - Srikakulam Corridor",
        ["Visakhapatnam", "Madhurawada", "Bheemunipatnam", "Anandapuram", "Tagarapuvalasa", "Padmanabham", "Bhogapuram", "Vizianagaram", "Srikakulam"],
    ),
    (
        "R6-VTZ-DVP",
        "Visakhapatnam - Yelamanchili - Devarapalli Corridor",
        ["Visakhapatnam", "Parawada", "Atchutapuram", "Yelamanchili", "Nakkapalli", "Payakaraopeta", "S. Rayavaram", "Sabbavaram", "K. Kotapadu", "Devarapalli"],
    ),
    (
        "R7-VJA-ELU",
        "Vijayawada - Amaravati - Delta Corridor",
        ["Vijayawada", "Amaravati", "Machilipatnam", "Bhimavaram", "Eluru"],
    ),
    (
        "R8-HYD-BLR",
        "Hyderabad - Kurnool - Bengaluru Corridor",
        ["Hyderabad", "Nalgonda", "Mahabubnagar", "Kurnool", "Anantapur", "Kadapa", "Bengaluru"],
    ),
]


def _station_code(name: str, existing: set[str]) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", name).upper()
    base = (cleaned[:5] or "STN")
    code = base
    i = 1
    while code in existing:
        i += 1
        code = f"{base[:4]}{i}"
    existing.add(code)
    return code


def seed_database(db: Session) -> None:
    # 1. System parameters
    defaults = {
        "BUS_CAPACITY": (str(settings.bus_capacity), "Standard capacity of an additional bus"),
        "MIN_ADDITIONAL_DEMAND": (str(settings.min_additional_demand), "Minimum waiting passengers to allocate a bus"),
        "MIN_ADDITIONAL_BUS_DEMAND": (str(settings.min_additional_demand), "Alias for minimum additional bus demand"),
        "DUPLICATE_WINDOW_MINUTES": (str(settings.duplicate_window_minutes), "Duplicate request suppression window"),
        "NORMAL_BUS_WAIT_WINDOW_MINUTES": (str(settings.normal_bus_wait_window_minutes), "Lookahead window for scheduled buses"),
    }
    for key, (val, desc) in defaults.items():
        if not db.get(SystemParameter, key):
            db.add(SystemParameter(key=key, value=val, description=desc))

    # 2. Stations
    existing_stations = {s.name: s for s in db.scalars(select(Station)).all()}
    existing_codes = {s.code for s in existing_stations.values()}
    for name in STATION_NAMES:
        if name not in existing_stations:
            st = Station(code=_station_code(name, existing_codes), name=name, is_active=True)
            db.add(st)
            db.flush()
            existing_stations[name] = st

    # 3. Routes & ordered stops
    existing_routes = {r.code: r for r in db.scalars(select(Route)).all()}
    for code, name, stop_names in CORRIDOR_ROUTES:
        route = existing_routes.get(code)
        if not route:
            route = Route(code=code, name=name, is_active=True)
            db.add(route)
            db.flush()
            existing_routes[code] = route
        has_stops = db.scalar(select(RouteStop).where(RouteStop.route_id == route.id).limit(1))
        if not has_stops:
            for order, stop_name in enumerate(stop_names, start=1):
                db.add(
                    RouteStop(
                        route_id=route.id,
                        station_id=existing_stations[stop_name].id,
                        stop_order=order,
                        distance_from_start_km=(order - 1) * 45,
                    )
                )

    # 4. Additional bus fleet (only seed if empty)
    if not db.scalar(select(AdditionalBus).limit(1)):
        fleet_plan = [
            ("Hyderabad", 10, "TS09-AB-10"),
            ("Vijayawada", 3, "AP16-AB-20"),
            ("Visakhapatnam", 3, "AP31-AB-30"),
            ("Secunderabad", 2, "TS09-AB-40"),
            ("Warangal", 2, "TS03-AB-50"),
            ("Karimnagar", 2, "TS02-AB-60"),
            ("Tirupati", 2, "AP03-AB-70"),
            ("Bengaluru", 2, "KA01-AB-80"),
            ("Chennai", 2, "TN01-AB-90"),
        ]
        for station_name, count, prefix in fleet_plan:
            st = existing_stations.get(station_name)
            if not st:
                continue
            for idx in range(1, count + 1):
                db.add(
                    AdditionalBus(
                        bus_number=f"{prefix}{idx:02d}",
                        capacity=settings.bus_capacity,
                        current_station_id=st.id,
                        status="available",
                    )
                )

    # 5. Scheduled bus baseline (only seed if empty)
    if not db.scalar(select(ScheduledBus).limit(1)):
        r1 = existing_routes.get("R1-HYD-MAA")
        if r1:
            dep_at = datetime.now(timezone.utc) + timedelta(minutes=10)
            sb = ScheduledBus(
                route_id=r1.id,
                departure_station_id=existing_stations["Hyderabad"].id,
                destination_station_id=existing_stations["Chennai"].id,
                departure_at=dep_at,
                status="scheduled",
            )
            db.add(sb)
            db.flush()
            # 7 segments on R1; leave 0 seats available during peak demo so demand triggers additional buses cleanly
            for seg_order in range(7):
                db.add(
                    ScheduledBusSegmentCapacity(
                        scheduled_bus_id=sb.id,
                        segment_order=seg_order,
                        available_seats=0,
                    )
                )

    # 6. Default demo accounts (only if missing)
    demo_accounts = [
        ("depot", "1001", "Depot@1", "school"),
        ("user", "9876543210", "Yaswanth@21", "school"),
    ]
    for role, identifier, password, answer in demo_accounts:
        exists = db.scalar(
            select(UserAccount).where(
                UserAccount.role == role,
                UserAccount.identifier == identifier,
            )
        )
        if not exists:
            db.add(
                UserAccount(
                    role=role,
                    identifier=identifier,
                    password_hash=hash_secret(password),
                    security_answer_hash=hash_secret(answer.lower()),
                )
            )

    db.commit()
