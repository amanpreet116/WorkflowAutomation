import secrets
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import router as auth_router
from app.api.files import router as files_router
from app.api.templates import router as templates_router
from app.api.workflows import router as workflows_router
from app.api.ws import router as ws_router
from app.core.config import settings
from app.core.logging import (
    bind_contextvars,
    clear_contextvars,
    configure_logging,
    get_logger,
)
from app.core.metrics import (
    observe_http_request,
    register_api_collectors,
    render_latest,
)
from app.db.session import get_db
from app.services.storage import init_storage

# Configure JSON logging as early as possible so anything emitted during import /
# startup (and later by uvicorn) is structured and correlated.
configure_logging()

logger = get_logger(__name__)

# Header used to accept an inbound correlation id and to echo the one we assign.
REQUEST_ID_HEADER = "X-Request-ID"
# Own path excluded from HTTP metrics so scrapes don't inflate their own counts.
METRICS_PATH = "/metrics"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Register the live-state Prometheus collector (WorkflowRun counts + queue
    # depth) once the app is up.
    register_api_collectors()
    # Ensure the object-storage bucket exists. Don't hard-fail startup if MinIO
    # is briefly unavailable — the rest of the API should still come up.
    if not settings.inline_execution:
        try:
            init_storage()
        except Exception:  # noqa: BLE001
            logger.warning("storage.init_failed", exc_info=True)
    yield


def _route_label(request: Request) -> str:
    """Low-cardinality label: the matched route template (e.g.
    ``/workflows/{workflow_id}/run``). Unmatched requests (404s, incl. random
    URL scans) collapse to a single ``unmatched`` label to bound cardinality."""
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


app = FastAPI(
    title="AI Workflow Automation Platform",
    description="Backend API for a scoped workflow automation platform.",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    """Assign (or accept) a request_id and bind it to every log line emitted
    while handling this request, so all logs for one request can be correlated.
    """
    # Reset any context leaked from a previous task on this worker thread, then
    # bind this request's id (honoring an inbound X-Request-ID if provided).
    clear_contextvars()
    request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
    bind_contextvars(request_id=request_id)

    start = time.perf_counter()
    logger.info(
        "request.start",
        method=request.method,
        path=request.url.path,
        client=request.client.host if request.client else None,
    )
    try:
        response = await call_next(request)
    except Exception:
        duration = time.perf_counter() - start
        # Record the failed request as a 500 for metrics (an unhandled exception
        # becomes a 500 response downstream).
        if request.url.path != METRICS_PATH:
            observe_http_request(request.method, _route_label(request), 500, duration)
        logger.exception(
            "request.error",
            method=request.method,
            path=request.url.path,
            duration_ms=round(duration * 1000, 2),
        )
        raise
    finally:
        clear_contextvars()

    duration = time.perf_counter() - start
    if request.url.path != METRICS_PATH:
        observe_http_request(
            request.method, _route_label(request), response.status_code, duration
        )
    logger.info(
        "request.finish",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=round(duration * 1000, 2),
    )
    response.headers[REQUEST_ID_HEADER] = request_id
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(workflows_router)
app.include_router(files_router)
app.include_router(templates_router)
app.include_router(ws_router)


@app.get("/metrics")
def metrics() -> Response:
    """Prometheus exposition endpoint (operational metrics; see app.core.metrics)."""
    body, content_type = render_latest()
    return Response(content=body, media_type=content_type)


@app.get("/")
def read_root() -> dict[str, str]:
    return {"message": "Backend skeleton is up and running."}


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}


@app.get("/cron/scheduler")
def scheduled_workflow_tick(request: Request) -> dict[str, int]:
    """Run the scheduler from Vercel Cron in the serverless profile.

    Vercel Hobby invokes this at most once daily. The Docker deployment keeps
    its existing once-per-minute Celery Beat scheduler.
    """
    if not settings.inline_execution:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    expected = settings.CRON_SECRET
    supplied = request.headers.get("authorization", "")
    if not expected or not secrets.compare_digest(supplied, f"Bearer {expected}"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)

    from app.workers.scheduler import run_scheduler_tick

    return run_scheduler_tick()
