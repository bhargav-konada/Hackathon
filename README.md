# Additional Bus Demand Allocation Backend

FastAPI and PostgreSQL backend for additional passenger-demand evaluation and bus allocation. It is not a ticket-booking system.

## Database design decision
You clarified that no database exists and asked me to create one. This project therefore contains a **new proposed PostgreSQL schema** in `sql/001_schema.sql`, with matching SQLAlchemy models in `app/models/entities.py`. This schema is based on your requirements, not on an existing database contract. Review it before production deployment.

## Structure
`app/main.py` application entry point; `core/` settings and DB; `models/` SQLAlchemy tables; `schemas/` Pydantic inputs; `api/` routes; `services/` workflows; `algorithms/` demand/segment logic; `sql/` PostgreSQL DDL; `tests/` tests.

## Install and run
Requires Python 3.11+ and PostgreSQL 14+.
```bash
createdb bus_demand
cp .env.example .env
# Edit DATABASE_URL in .env
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
psql "$DATABASE_URL" -f sql/001_schema.sql
uvicorn app.main:app --reload
```
Swagger: `http://127.0.0.1:8000/docs`.

## Identity and security
Passenger endpoints currently use `X-Person-ID` as a development integration placeholder. It is not authentication. Before production, replace it with a verified JWT/OIDC/session identity. Never trust a passenger ID supplied by an untrusted browser. Protect operator endpoints with role-based authorization, use TLS, secrets management, backups and restricted CORS.

## Business rules implemented in the starter
- Duplicate detection uses a PostgreSQL transaction-scoped advisory lock keyed by person and OD, and checks the last accepted request against the 20-minute window.
- Bus count uses `floor(P/50) + (1 if P%50 >= 25 else 0)`.
- OD directions are separate and route-stop order comes from PostgreSQL.
- Allocation evaluation is serialized with a PostgreSQL advisory transaction lock.
- Bus assignment uses row locks and a partial unique index to prevent an additional bus having two active assignments.
- Segment records are generated for each route segment traversed by the OD pair.
- Assignment does not mark passengers served.

## API
See `API_CONTRACT.md` and `/docs`. Passenger request endpoints require `X-Person-ID`.
- Health/config: `GET /health`, `GET /api/v1/config`
- Stations/routes: `GET /api/v1/stations`, `/stations/{id}`, `/routes`, `/routes/{id}`, `/routes/{id}/stops`
- Requests: `POST /api/v1/requests`, `GET /api/v1/requests`, `GET /api/v1/requests/{id}`, `POST /api/v1/requests/{id}/cancel`
- Demand: `GET /api/v1/demand/summary`, `/by-route`, `/by-destination`, `/by-segment`, `POST /api/v1/demand/evaluate`
- Buses: `GET /api/v1/scheduled-buses`, `/scheduled-buses/availability`, `/additional-buses`
- Allocations: `GET /api/v1/allocations`, `/allocations/{id}`, `POST /api/v1/allocations/evaluate`, `POST /api/v1/allocations/{id}/assign-bus`, `POST /api/v1/allocations/{id}/mark-served`
- History: `GET /api/v1/service/history`

## Tests
```bash
pytest -q
```
Set `TEST_DATABASE_URL` to a separate PostgreSQL test database to enable the PostgreSQL connectivity test. SQLite is not used.

## Four-person GitHub collaboration
Use feature branches and pull requests. Suggested ownership: schema/migrations; models/repositories; services/algorithms; API/tests/docs. Give each developer an individual least-privilege DB account or use a secrets manager. Keep the database private and access it through VPN/private networking or a controlled bastion. GitHub does not host PostgreSQL. Never commit `.env`.

## Production hardening still required
This is a generated starter and has not been run against your PostgreSQL server. Before live dispatch, complete and integration-test: segment-by-segment normal-bus matching (including route coverage and departure station), atomic reservation of scheduled capacity, partial request service/cancellation accounting, idempotent evaluation-run tracking, destination-extension policy across nested destinations, operator authorization, and service completion/boarding confirmation. The `mark-served` endpoint intentionally returns 501 rather than falsely marking allocated demand as served. Run concurrency tests on PostgreSQL before describing the system as production-ready.
