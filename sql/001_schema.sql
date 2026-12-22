-- Proposed PostgreSQL DDL matching app/models/entities.py
-- Run with: psql "$DATABASE_URL" -f sql/001_schema.sql

CREATE TABLE IF NOT EXISTS user_accounts (
    id SERIAL PRIMARY KEY,
    role VARCHAR(16) NOT NULL,
    identifier VARCHAR(64) NOT NULL,
    password_hash VARCHAR(256) NOT NULL,
    security_answer_hash VARCHAR(256) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_user_accounts_role_identifier UNIQUE (role, identifier)
);
CREATE INDEX IF NOT EXISTS ix_user_accounts_role ON user_accounts (role);
CREATE INDEX IF NOT EXISTS ix_user_accounts_identifier ON user_accounts (identifier);

CREATE TABLE IF NOT EXISTS stations (
    id SERIAL PRIMARY KEY,
    code VARCHAR(30) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS routes (
    id SERIAL PRIMARY KEY,
    code VARCHAR(40) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS route_stops (
    id SERIAL PRIMARY KEY,
    route_id INTEGER NOT NULL REFERENCES routes(id) ON DELETE CASCADE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    stop_order INTEGER NOT NULL,
    distance_from_start_km INTEGER,
    CONSTRAINT uq_route_stops_route_order UNIQUE (route_id, stop_order)
);
CREATE INDEX IF NOT EXISTS ix_route_stops_route_id ON route_stops (route_id);

CREATE TABLE IF NOT EXISTS system_parameters (
    key VARCHAR(100) PRIMARY KEY,
    value VARCHAR(300) NOT NULL,
    description TEXT
);

CREATE TABLE IF NOT EXISTS passenger_requests (
    id SERIAL PRIMARY KEY,
    person_id VARCHAR(128) NOT NULL,
    route_id INTEGER NOT NULL REFERENCES routes(id),
    source_station_id INTEGER NOT NULL REFERENCES stations(id),
    destination_station_id INTEGER NOT NULL REFERENCES stations(id),
    passenger_count INTEGER NOT NULL DEFAULT 1 CHECK (passenger_count > 0),
    travel_date VARCHAR(10),
    travel_time VARCHAR(5),
    status VARCHAR(24) NOT NULL DEFAULT 'accepted',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (source_station_id <> destination_station_id)
);
CREATE INDEX IF NOT EXISTS ix_passenger_requests_person_id ON passenger_requests (person_id);
CREATE INDEX IF NOT EXISTS ix_passenger_requests_route_id ON passenger_requests (route_id);
CREATE INDEX IF NOT EXISTS ix_passenger_requests_status ON passenger_requests (status);
CREATE INDEX IF NOT EXISTS ix_request_person_od_created
    ON passenger_requests (person_id, source_station_id, destination_station_id, created_at);

CREATE TABLE IF NOT EXISTS scheduled_buses (
    id SERIAL PRIMARY KEY,
    route_id INTEGER NOT NULL REFERENCES routes(id),
    departure_station_id INTEGER NOT NULL REFERENCES stations(id),
    destination_station_id INTEGER NOT NULL REFERENCES stations(id),
    departure_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'scheduled'
);
CREATE INDEX IF NOT EXISTS ix_scheduled_buses_route_id ON scheduled_buses (route_id);
CREATE INDEX IF NOT EXISTS ix_scheduled_buses_departure_at ON scheduled_buses (departure_at);

CREATE TABLE IF NOT EXISTS scheduled_bus_segment_capacity (
    id SERIAL PRIMARY KEY,
    scheduled_bus_id INTEGER NOT NULL REFERENCES scheduled_buses(id) ON DELETE CASCADE,
    segment_order INTEGER NOT NULL,
    available_seats INTEGER NOT NULL CHECK (available_seats >= 0),
    CONSTRAINT uq_scheduled_bus_segment UNIQUE (scheduled_bus_id, segment_order)
);

CREATE TABLE IF NOT EXISTS additional_buses (
    id SERIAL PRIMARY KEY,
    bus_number VARCHAR(40) NOT NULL UNIQUE,
    capacity INTEGER NOT NULL DEFAULT 50,
    current_station_id INTEGER NOT NULL REFERENCES stations(id),
    status VARCHAR(24) NOT NULL DEFAULT 'available'
);
CREATE INDEX IF NOT EXISTS ix_additional_buses_status ON additional_buses (status);

CREATE TABLE IF NOT EXISTS allocations (
    id SERIAL PRIMARY KEY,
    route_id INTEGER NOT NULL REFERENCES routes(id),
    source_station_id INTEGER NOT NULL REFERENCES stations(id),
    destination_station_id INTEGER NOT NULL REFERENCES stations(id),
    requested_passengers INTEGER NOT NULL,
    normal_bus_covered INTEGER NOT NULL DEFAULT 0,
    additional_bus_required INTEGER NOT NULL DEFAULT 0,
    additional_bus_assigned INTEGER NOT NULL DEFAULT 0,
    pending_passengers INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(24) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_allocations_status ON allocations (status);

CREATE TABLE IF NOT EXISTS allocation_requests (
    id SERIAL PRIMARY KEY,
    allocation_id INTEGER NOT NULL REFERENCES allocations(id) ON DELETE CASCADE,
    request_id INTEGER NOT NULL REFERENCES passenger_requests(id),
    allocated_passengers INTEGER NOT NULL CHECK (allocated_passengers > 0),
    CONSTRAINT uq_allocation_requests UNIQUE (allocation_id, request_id)
);
CREATE INDEX IF NOT EXISTS ix_allocation_requests_allocation_id ON allocation_requests (allocation_id);
CREATE INDEX IF NOT EXISTS ix_allocation_requests_request_id ON allocation_requests (request_id);

CREATE TABLE IF NOT EXISTS allocation_segments (
    id SERIAL PRIMARY KEY,
    allocation_id INTEGER NOT NULL REFERENCES allocations(id) ON DELETE CASCADE,
    segment_order INTEGER NOT NULL,
    from_station_id INTEGER NOT NULL REFERENCES stations(id),
    to_station_id INTEGER NOT NULL REFERENCES stations(id),
    passenger_count INTEGER NOT NULL CHECK (passenger_count >= 0),
    CONSTRAINT uq_allocation_segments UNIQUE (allocation_id, segment_order)
);

CREATE TABLE IF NOT EXISTS bus_assignments (
    id SERIAL PRIMARY KEY,
    allocation_id INTEGER NOT NULL REFERENCES allocations(id),
    additional_bus_id INTEGER NOT NULL REFERENCES additional_buses(id),
    status VARCHAR(24) NOT NULL DEFAULT 'assigned',
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_bus_assignments_allocation_id ON bus_assignments (allocation_id);
CREATE INDEX IF NOT EXISTS ix_bus_assignments_additional_bus_id ON bus_assignments (additional_bus_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_bus_assignment
    ON bus_assignments (additional_bus_id)
    WHERE status = 'assigned';

CREATE TABLE IF NOT EXISTS service_history (
    id SERIAL PRIMARY KEY,
    allocation_id INTEGER NOT NULL REFERENCES allocations(id),
    request_id INTEGER REFERENCES passenger_requests(id),
    event_type VARCHAR(30) NOT NULL,
    passenger_count INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_service_history_allocation_id ON service_history (allocation_id);

CREATE TABLE IF NOT EXISTS audit_logs (
    id SERIAL PRIMARY KEY,
    actor_id VARCHAR(128),
    entity_type VARCHAR(60) NOT NULL,
    entity_id VARCHAR(80) NOT NULL,
    action VARCHAR(80) NOT NULL,
    details TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
