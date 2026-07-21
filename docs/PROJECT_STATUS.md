# AI Workflow Automation Platform — Project Status (through Phase 4)

A production-oriented, scoped workflow automation platform (a focused
n8n/Zapier-style tool): build workflow DAGs visually, run them on a distributed
task queue, and watch execution live.

**Stack:** Next.js 14 (App Router, TS, Tailwind) · FastAPI · PostgreSQL · Redis ·
RabbitMQ · MinIO · Celery · Docker Compose.

---

## Table of contents
- [Architecture overview](#architecture-overview)
- [Phase 1 — Foundations](#phase-1--foundations)
- [Phase 2 — Workflows & the visual builder](#phase-2--workflows--the-visual-builder)
- [Phase 3 — Validation & execution engine](#phase-3--validation--execution-engine)
- [Phase 4 — Real-time, reliability & storage](#phase-4--real-time-reliability--storage)
- [API reference](#api-reference)
- [Data model](#data-model)
- [Running locally](#running-locally)
- [Known caveats / next up](#known-caveats--next-up)

---

## Architecture overview

```
                         ┌──────────────────────────────┐
                         │  Next.js frontend (:3000)      │
                         │  React Flow builder + live UI  │
                         └───────────────┬────────────────┘
                                         │ REST + WebSocket (JWT)
                                         ▼
┌──────────────────────────────────────────────────────────────────┐
│  FastAPI (:8000)                                                    │
│  auth · workflows CRUD · run trigger · WS stream · storage          │
└───┬───────────────┬───────────────┬───────────────┬────────────────┘
    │ async SQLA    │ enqueue        │ pub/sub        │ presigned URLs
    ▼               ▼ (RabbitMQ)     ▼ (Redis)        ▼
┌────────┐   ┌──────────────┐   ┌──────────┐   ┌──────────┐
│Postgres│   │ Celery worker │──▶│  Redis   │   │  MinIO   │
│        │◀──│ orchestrator  │   │ (events, │   │ (files)  │
│        │   │ + node execs  │   │  locks)  │   │          │
└────────┘   └──────────────┘   └──────────┘   └──────────┘
      ▲ sync SQLA (psycopg2)
```

Key design points:
- **Async API, sync worker.** FastAPI uses async SQLAlchemy (`asyncpg`); Celery
  tasks are plain sync functions using a separate sync engine (`psycopg2`).
- **Split dispatch.** The API only creates a `WorkflowRun` and enqueues an
  orchestration task; the worker computes execution levels and dispatches nodes.
- **Everything decoupled through Redis/RabbitMQ** so the UI, API, and workers
  scale independently.

---

## Phase 1 — Foundations

**Repo skeleton & infra**
- Monorepo: `/frontend`, `/backend`, `/docker`, root `README.md` + `.env.example`.
- `docker/docker-compose.yml` runs Postgres 16, Redis 7, RabbitMQ 3 (mgmt UI),
  MinIO (+ one-shot bucket init), and the Celery worker. Named volumes for
  persistence.
- Host port remaps to avoid clashes with native services: **Postgres 5433**,
  **Redis 6380** (containers still use 5432/6379 internally).

**Database layer**
- Async engine + session factory (`app/db/session.py`), declarative base
  (`app/db/base.py`), plus a sync engine for the worker (`app/db/sync_session.py`).
- Alembic configured to read the DB URL from env (no hardcoding).
- `GET /health` pings the DB.

**Authentication & authorization**
- `User` model: `id` (UUID), `email` (unique), `hashed_password`, `role`
  (admin/editor/viewer), timestamps.
- Password hashing via `passlib`/`bcrypt` (bcrypt pinned to 4.0.1 for
  compatibility). JWT access (~30 min) + refresh (~7 days) tokens via PyJWT.
- Endpoints: `POST /auth/register` (defaults to `editor`), `/auth/login`,
  `/auth/refresh`, `GET /auth/me`.
- **RBAC:** `require_role(*roles)` dependency factory returns 403 for
  disallowed roles (`GET /auth/admin-only` proves it).

---

## Phase 2 — Workflows & the visual builder

**Backend models & CRUD**
- `Workflow`: `id`, `owner_id`→User, `name`, `description`, `version`,
  `graph_json` (JSONB: React Flow nodes/edges), `status`
  (draft/published/archived), timestamps.
- CRUD routes with ownership/role checks: create (editor/admin), list (own, or
  all for admin), get, update, soft-delete (→ archived), publish.

**Frontend**
- Auth pages (`/login`, `/register`), `useAuth` context, `/lib/api.ts` client
  (JWT in `localStorage`, transparent refresh-on-401), client-side guard on
  `/dashboard`.
- **React Flow builder** (`/workflows/new`, `/workflows/[id]`): full-height
  canvas, pan/zoom, grid, minimap; draggable **node palette** (8 types).
- Custom **HTTP Request** node + a shared **GenericNode** for the other types —
  all with consistent left(target)→right(source) handles.
- **Config side-panel**: per-type forms (HTTP Request, AI Processing) + generic
  JSON editor for the rest; edits reflect in the on-canvas summary.
- **Save/load** wired to the CRUD API with toasts and loading/404/403 states.

---

## Phase 3 — Validation & execution engine

**DAG utilities** (`app/services/dag.py`, pure + unit-tested)
- `validate_dag(graph)` → list of errors: cycles, orphan nodes, edges to
  missing nodes, non-start nodes with no incoming edge. Start nodes =
  `scheduled_task`/`trigger`/`start`.
- `topological_sort(graph)` → execution **levels** (Kahn's algorithm); level 0
  runs in parallel, level N depends only on earlier levels.
- Publishing (and running) is gated on `validate_dag()` passing (else 400).

**Celery orchestrator** (`app/workers/orchestrator.py`)
- `POST /workflows/{id}/run` creates a `WorkflowRun` (pending) and enqueues
  orchestration.
- Orchestrator sorts into levels, creates a `NodeExecution` per node, dispatches
  level 0, and advances level-by-level as nodes finish.
- **Atomic claims** (`UPDATE … RETURNING`) ensure each node transition and each
  level advance happens exactly once, even with parallel task completions.
- **Node executors:** placeholder (sleep→succeed) for most types; a **real HTTP
  Request executor** (`app/workers/nodes/http_request.py`) with
  `{{node_id.field}}` templating from upstream outputs, response captured to
  `output_data`.
- **Retries & failure propagation:** transient failures (network/timeout/5xx)
  retry up to 3× with exponential backoff (`retry_count` incremented);
  permanent failures (4xx/misconfig) fail immediately. A failed node's
  dependents are marked **skipped**; independent branches keep running. The run
  ends **failed** if any node failed, else **succeeded**.
- `GET /workflows/{id}/runs/{run_id}` returns run status + all node executions.

---

## Phase 4 — Real-time, reliability & storage

**Redis pub/sub events** (`app/services/events.py`)
- Every status change publishes JSON to channel `run:{run_id}`:
  - `node_status` — `{node_id, status, retry_count?, output_summary?, error?, timestamp}`
  - `run_status`  — `{status, error?, timestamp}`
- Publishing is best-effort (never breaks execution) and fired after each DB
  commit so events reflect committed state, in order.

**WebSocket streaming** (`app/api/ws.py`)
- `GET /ws/runs/{run_id}?token=<JWT>`: authenticates via query-param JWT,
  authorizes owner/admin, subscribes to `run:{run_id}`, and forwards every
  message to the client. Multiple clients per run supported (Redis fan-out);
  subscriptions are always torn down on disconnect.

**Frontend live visualization** (`workflow-builder.tsx`, `run-log-panel.tsx`)
- **Run** button triggers a run, opens the WS, shows a connection indicator
  (connecting/connected/disconnected).
- **Node highlighting** driven by events: pending (grey) → running (pulsing
  amber) → succeeded (green) / failed (red) / skipped (dashed). Terminal
  `run_status` shows a summary toast and closes the socket.
- **Collapsible run-log drawer**: timestamped line per event; clicking a node
  focuses/scrolls its entries; clicking a failed node fetches the full error via
  `GET …/runs/{run_id}`.
- **Reconnect on return:** `?run=<id>` in the URL lets a reload re-fetch current
  state (so finished nodes aren't stale) and reconnect only if still running.

**Reliability — distributed dispatch lock** (`app/services/locks.py`)
- Before creating/enqueuing a run, acquire a Redis lock
  `lock:workflow:{id}` (`SET NX PX`, ~5s). If not acquired → **409 Conflict**
  (prevents duplicate runs from a double-click or racing triggers). Released
  right after dispatch, so legitimate re-runs aren't blocked. Safe release via a
  compare-and-delete Lua script. Covered by tests
  (`tests/test_run_dispatch_lock.py`).

**Object storage** (`app/services/storage.py`)
- MinIO client; `init_storage()` ensures the `workflow-files` bucket on startup
  (via app lifespan).
- Presigned **PUT/GET** URLs (short-lived) for direct browser↔MinIO transfer,
  plus `upload_bytes` / `download_bytes` for server-side worker access.
- `POST /test/storage` proves the round-trip both ways.

---

## API reference

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/auth/register` | – | Create user (role `editor`) |
| POST | `/auth/login` | – | Access + refresh tokens |
| POST | `/auth/refresh` | – | New access token |
| GET | `/auth/me` | any | Current user |
| GET | `/auth/admin-only` | admin | RBAC demo |
| POST | `/workflows` | editor/admin | Create |
| GET | `/workflows` | any | List (own / all for admin) |
| GET | `/workflows/{id}` | owner/admin | Get one |
| PUT | `/workflows/{id}` | editor/admin | Update |
| DELETE | `/workflows/{id}` | editor/admin | Soft delete (archive) |
| POST | `/workflows/{id}/publish` | editor/admin | Validate + publish |
| POST | `/workflows/{id}/run` | editor/admin | Trigger run (locked; 409 on race) |
| GET | `/workflows/{id}/runs/{run_id}` | owner/admin | Run + node statuses |
| WS | `/ws/runs/{run_id}?token=` | owner/admin | Live event stream |
| POST | `/test/storage` | – | Storage round-trip demo |
| POST | `/test/enqueue`, GET `/test/result/{id}` | – | Celery demo |
| GET | `/health` | – | DB health |

---

## Data model

- **User** — id, email, hashed_password, role(admin/editor/viewer), timestamps.
- **Workflow** — id, owner_id, name, description, version, graph_json, status
  (draft/published/archived), timestamps.
- **WorkflowRun** — id, workflow_id, status
  (pending/running/succeeded/failed/cancelled/skipped), triggered_by,
  started_at, finished_at, error_message.
- **NodeExecution** — id, run_id, node_id, status, input_data, output_data,
  error, retry_count, started_at, finished_at.

---

## Running locally

From the project root (`cp .env.example .env` first if needed):

```bash
# 1. Infra + worker
docker compose -f docker/docker-compose.yml --env-file .env up -d

# 2. Backend API (migrations, then server)
cd backend && source .venv/bin/activate
set -a && source ../.env && set +a
alembic upgrade head
uvicorn app.main:app --reload            # http://localhost:8000

# 3. Frontend
cd frontend && npm run dev               # http://localhost:3000
```

Build a workflow starting with a **Scheduled Task** node (the only valid start
node), Save, then Run and watch the canvas + run log update live.

Service consoles: RabbitMQ `http://localhost:15672`, MinIO
`http://localhost:9001` (defaults `workflow`/`workflow` and
`minioadmin`/`minioadmin`).

---

## Known caveats / next up

- **File Upload node executor** — storage layer is ready; the executor is the
  next step.
- **Auth for WebSocket** passes the JWT as a query param and doesn't auto-refresh
  on expiry (the initial REST calls do).
- **`localStorage` tokens** are simple but XSS-exposed; guards are client-side.
- Remaining node types (OCR, AI Processing, DB Operation, Email, Conditional,
  Scheduled) still use the placeholder executor.
- Throwaway `/test/*` endpoints should be removed before production.
