# SmartBus — Additional Bus Demand Allocation

Integrated FastAPI backend + `smartbus.html` frontend for additional passenger-demand evaluation and bus allocation. It is not a ticket-booking system.

## What is integrated
- **Single-server full stack**: `app/main.py` serves `smartbus.html` at `/` and exposes the REST API under `/api/v1` (Swagger at `/docs`, health at `/health`).
- **Database support**:
  - **PostgreSQL** DDL is provided in `sql/001_schema.sql` (matching `app/models/entities.py`), with PostgreSQL advisory locks (`pg_advisory_xact_lock`), `clock_timestamp()` duplicate checks, and partial unique index `uq_active_bus_assignment`.
  - **SQLite fallback** works out of the box for local development/testing when `DATABASE_URL` is not set (defaults to `sqlite:///./smartbus.db`), with foreign keys enabled, partial unique index (`sqlite_where`), and automatic idempotent seeding on startup (`app/core/seed.py`).
- **Seeded reference data**:
  - All 57 stations from `smartbus.html` mapped across 8 corridor routes (`R1-HYD-MAA` through `R8-HYD-BLR`).
  - Additional bus fleet stationed across depots (10 at Hyderabad plus regional hubs) and a baseline scheduled bus.
  - Demo accounts: Passenger `9876543210` / `Yaswanth@21` and Depot `1001` / `Depot@1` (security answer: `school`).
- **Frontend (`smartbus.html`)**:
  - Wired to live backend APIs for authentication, station/route matching, request submission/cancellation, live demand aggregation, demo loading, demand evaluation, bus allocation, and passenger allocation alerts.
  - Uses the backend's `buses_required(P) = floor(P/50) + (1 if P%50 >= 25 else 0)` rule.

## Structure
`app/main.py` application entry point & UI serving; `app/core/` settings, DB, security & seeding; `app/models/` SQLAlchemy tables; `app/schemas/` Pydantic inputs; `app/api/` routes; `app/services/` workflows; `app/algorithms/` demand/segment logic; `sql/001_schema.sql` PostgreSQL DDL; `smartbus.html` integrated UI; `tests/` unit & integration tests.

## Quick Start (local dev with SQLite)
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```
Open:
- UI: `http://127.0.0.1:8000`
- Swagger: `http://127.0.0.1:8000/docs`
- Health: `http://127.0.0.1:8000/health`

## Quick Start (PostgreSQL)
Requires Python 3.11+ and PostgreSQL 14+.
```bash
createdb bus_demand
cp .env.example .env
# Edit DATABASE_URL in .env to point to PostgreSQL
pip install -r requirements.txt
psql "$DATABASE_URL" -f sql/001_schema.sql
uvicorn app.main:app --reload
```

## API overview (`/api/v1`)
Passenger request endpoints require `X-Person-ID` (development placeholder only).
- Health/config: `GET /health`, `GET /api/info`, `GET /api/v1/config`
- Auth: `POST /api/v1/auth/signup`, `/auth/login`, `/auth/forgot-password`
- Stations/routes: `GET /api/v1/stations`, `/stations/{id}`, `/routes`, `/routes/match`, `/routes/{id}`, `/routes/{id}/stops`
- Requests: `POST /api/v1/requests`, `GET /api/v1/requests`, `GET /api/v1/my-requests`, `GET /api/v1/requests/{id}`, `POST /api/v1/requests/{id}/cancel`
- Demand: `GET /api/v1/demand/summary`, `/by-route`, `/by-destination`, `/by-segment`, `POST /api/v1/demand/evaluate`
- Buses: `GET /api/v1/scheduled-buses`, `/scheduled-buses/availability`, `/additional-buses`
- Allocations: `GET /api/v1/allocations`, `/allocations/{id}`, `/allocations/{id}/segments`, `POST /api/v1/allocations/evaluate`, `/allocations/{id}/assign-bus`, `/allocations/{id}/auto-assign`, `/allocations/{id}/mark-served` (501 per contract)
- Depot & Demo: `GET /api/v1/depot/overview`, `POST /api/v1/depot/dispatch-od`, `POST /api/v1/demo/load`, `POST /api/v1/demo/simulate-and-allocate`
- History: `GET /api/v1/service/history`

## Tests
```bash
pytest -q
```
Set `TEST_DATABASE_URL` to a separate PostgreSQL test database to also run `tests/test_postgres_integration.py`.

## Production hardening still required
Before live dispatch, replace `X-Person-ID` with verified JWT/OIDC session auth, enforce role-based authorization on operator/depot endpoints, add TLS and secrets management, implement atomic scheduled-bus capacity reservation, and complete per-trip boarding confirmation for `mark-served` (currently returns 501 per `API_CONTRACT.md`).
