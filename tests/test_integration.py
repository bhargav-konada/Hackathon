import os
import tempfile
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.core.seed import STATION_NAMES, seed_database
from app.main import app


@pytest.fixture()
def client():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    url = f"sqlite:///{db_path}"
    test_engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(test_engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=test_engine)
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    with TestingSession() as db:
        seed_database(db)

    def _override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as tc:
            yield tc
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)


def test_frontend_and_health(client: TestClient):
    home = client.get("/")
    assert home.status_code == 200
    assert "SmartBus" in home.text

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"


def test_seeded_stations_and_routes_cover_all_57(client: TestClient):
    stations = client.get("/api/v1/stations?limit=200").json()
    names = {s["name"] for s in stations}
    assert len(stations) == 57
    assert set(STATION_NAMES) == names

    routes = client.get("/api/v1/routes").json()
    assert len(routes) >= 8
    covered_ids = set()
    for r in routes:
        stops = client.get(f"/api/v1/routes/{r['id']}/stops").json()
        covered_ids.update(st["station_id"] for st in stops)
    assert covered_ids == {s["id"] for s in stations}


def test_auth_lifecycle(client: TestClient):
    # Pre-seeded demo accounts work
    res = client.post("/api/v1/auth/login", json={"role": "depot", "identifier": "1001", "password": "Depot@1"})
    assert res.status_code == 200
    pax = client.post("/api/v1/auth/login", json={"role": "user", "identifier": "9876543210", "password": "Yaswanth@21"})
    assert pax.status_code == 200


def test_file_origin_cors_allowed(client: TestClient):
    r = client.get("/api/v1/stations?limit=200", headers={"Origin": "null"})
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "null"


def test_auth_signup_and_reset(client: TestClient):

    # Signup + duplicate + login + wrong pass + forgot password
    su = client.post(
        "/api/v1/auth/signup",
        json={"role": "user", "identifier": "9123456789", "password": "Pass@1", "security_answer": "Alpha"},
    )
    assert su.status_code == 201
    dup = client.post(
        "/api/v1/auth/signup",
        json={"role": "user", "identifier": "9123456789", "password": "Pass@1", "security_answer": "Alpha"},
    )
    assert dup.status_code == 409

    bad_pw = client.post("/api/v1/auth/login", json={"role": "user", "identifier": "9123456789", "password": "Wrong@1"})
    assert bad_pw.status_code == 401

    bad_ans = client.post(
        "/api/v1/auth/forgot-password",
        json={"role": "user", "identifier": "9123456789", "security_answer": "Beta", "new_password": "New@23"},
    )
    assert bad_ans.status_code == 403

    reset = client.post(
        "/api/v1/auth/forgot-password",
        json={"role": "user", "identifier": "9123456789", "security_answer": "alpha", "new_password": "New@23"},
    )
    assert reset.status_code == 200

    ok = client.post("/api/v1/auth/login", json={"role": "user", "identifier": "9123456789", "password": "New@23"})
    assert ok.status_code == 200


def test_request_duplicate_and_cancel(client: TestClient):
    stations = {s["name"]: s["id"] for s in client.get("/api/v1/stations?limit=200").json()}
    hyd, vja, wgl = stations["Hyderabad"], stations["Vijayawada"], stations["Warangal"]

    # Missing header -> 401
    assert client.post("/api/v1/requests", json={"route_id": 1, "source_station_id": hyd, "destination_station_id": vja}).status_code == 401

    # Match route
    matched = client.get(f"/api/v1/routes/match?source_station_id={hyd}&destination_station_id={vja}")
    assert matched.status_code == 200
    rid = matched.json()[0]["id"]

    # Invalid station not on route -> 422
    araku = stations["Araku Valley"]
    bad = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9999999991"},
        json={"route_id": rid, "source_station_id": hyd, "destination_station_id": araku},
    )
    assert bad.status_code == 422

    # Valid request
    req = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9999999991"},
        json={"route_id": rid, "source_station_id": hyd, "destination_station_id": vja, "travel_date": "2027-01-01", "travel_time": "08:00"},
    )
    assert req.status_code == 201
    req_id = req.json()["id"]

    # Duplicate within 20 min -> 409
    dup = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9999999991"},
        json={"route_id": rid, "source_station_id": hyd, "destination_station_id": vja},
    )
    assert dup.status_code == 409

    # Reverse direction is distinct -> 201
    rev = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9999999991"},
        json={"route_id": rid, "source_station_id": vja, "destination_station_id": hyd},
    )
    assert rev.status_code == 201

    # Cancel and resubmit
    assert client.post(f"/api/v1/requests/{req_id}/cancel", headers={"X-Person-ID": "9999999991"}).status_code == 200
    resub = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9999999991"},
        json={"route_id": rid, "source_station_id": hyd, "destination_station_id": vja},
    )
    assert resub.status_code == 201

    # Different OD same route check works
    assert client.get(f"/api/v1/routes/match?source_station_id={hyd}&destination_station_id={wgl}").status_code == 200


def test_demo_evaluate_assign_and_overview(client: TestClient):
    stations = {s["name"]: s["id"] for s in client.get("/api/v1/stations?limit=200").json()}
    hyd, vja, krm = stations["Hyderabad"], stations["Vijayawada"], stations["Karimnagar"]

    # Load demo (26 VJA, 30 WGL, 80 KRM = 136 requests)
    loaded = client.post("/api/v1/demo/load")
    assert loaded.status_code == 200
    assert loaded.json()["loaded_requests"] == 136

    # Reloading demo is idempotent
    loaded2 = client.post("/api/v1/demo/load")
    assert loaded2.status_code == 200
    assert loaded2.json()["loaded_requests"] == 136

    # Add a real passenger on Hyderabad -> Vijayawada
    rid_vja = client.get(f"/api/v1/routes/match?source_station_id={hyd}&destination_station_id={vja}").json()[0]["id"]
    p_req = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9876543210"},
        json={"route_id": rid_vja, "source_station_id": hyd, "destination_station_id": vja, "travel_date": "2027-01-01", "travel_time": "08:00"},
    )
    assert p_req.status_code == 201

    # Check segment loads before evaluation (enriched with human-readable names)
    segs = client.get("/api/v1/demand/by-segment").json()
    assert len(segs["live"]) > 0
    assert segs["live"][0]["from_name"]
    assert segs["live"][0]["to_name"]
    assert segs["live"][0]["route_code"]

    # Check scheduled buses include enriched route/station names and min seats
    sched = client.get("/api/v1/scheduled-buses").json()
    assert len(sched) >= 1
    assert sched[0]["route_code"]
    assert sched[0]["departure_station_name"]
    assert "min_available_seats" in sched[0]

    # Depot overview shows 3 crowded OD pairs
    ov = client.get("/api/v1/depot/overview").json()
    assert ov["stats"]["total_requests"] == 137
    assert ov["stats"]["routes_needing_bus"] == 3

    # Evaluate all routes -> 3 allocations created (VJA:1, WGL:1, KRM:2)
    eval1 = client.post("/api/v1/allocations/evaluate", json={}).json()
    assert len(eval1) == 3

    # Re-evaluating creates no duplicate allocations (remaining 30 unallocated on KRM already covered by 2nd bus? Wait: 80 <= 2*50!)
    eval2 = client.post("/api/v1/allocations/evaluate", json={}).json()
    assert len(eval2) == 0

    allocs = client.get("/api/v1/allocations").json()
    krm_alloc = next(a for a in allocs if a["destination_station_id"] == krm)
    vja_alloc = next(a for a in allocs if a["destination_station_id"] == vja)
    assert krm_alloc["additional_bus_required"] == 2
    assert vja_alloc["additional_bus_required"] == 1

    # Partial assignment on 2-bus KRM allocation
    hyd_buses = [
        b for b in client.get("/api/v1/additional-buses").json()
        if b["current_station_id"] == hyd and b["status"] == "available"
    ]
    a1 = client.post(f"/api/v1/allocations/{krm_alloc['id']}/assign-bus", json={"additional_bus_id": hyd_buses[0]["id"]})
    assert a1.status_code == 200
    assert a1.json()["status"] == "partially_assigned"

    # Re-using the same bus fails with 409
    dup_bus = client.post(f"/api/v1/allocations/{vja_alloc['id']}/assign-bus", json={"additional_bus_id": hyd_buses[0]["id"]})
    assert dup_bus.status_code == 409

    # Auto-assign completes remaining bus on KRM allocation
    auto = client.post(f"/api/v1/allocations/{krm_alloc['id']}/auto-assign")
    assert auto.status_code == 200
    assert auto.json()["allocation"]["status"] == "assigned"
    assert auto.json()["shortfall"] == 0

    # Auto-assign VJA allocation so our real passenger sees bus allocated
    auto_vja = client.post(f"/api/v1/allocations/{vja_alloc['id']}/auto-assign")
    assert auto_vja.status_code == 200
    my = client.get("/api/v1/my-requests", headers={"X-Person-ID": "9876543210"}).json()
    assert my[0]["allocation_status"] == "assigned"
    assert len(my[0]["assigned_buses"]) == 1

    # Segment endpoint includes persisted allocation segments
    persisted_segs = client.get(f"/api/v1/allocations/{vja_alloc['id']}/segments").json()
    assert len(persisted_segs) >= 1

    # mark-served remains 501 per API contract
    assert client.post(f"/api/v1/allocations/{vja_alloc['id']}/mark-served").status_code == 501


def test_simulate_and_allocate_showcase(client: TestClient):
    stations = {s["name"]: s["id"] for s in client.get("/api/v1/stations?limit=200").json()}
    vtz, ark = stations["Visakhapatnam"], stations["Araku Valley"]
    rid = client.get(f"/api/v1/routes/match?source_station_id={vtz}&destination_station_id={ark}").json()[0]["id"]

    req = client.post(
        "/api/v1/requests",
        headers={"X-Person-ID": "9000000001"},
        json={"route_id": rid, "source_station_id": vtz, "destination_station_id": ark},
    )
    assert req.status_code == 201

    sim = client.post(
        "/api/v1/demo/simulate-and-allocate",
        json={"route_id": rid, "source_station_id": vtz, "destination_station_id": ark},
    )
    assert sim.status_code == 200
    assert sim.json()["allocation"]["status"] == "assigned"
    assert len(sim.json()["assigned_bus_numbers"]) == 1
