"""Prometheus metrics for the platform's *operational* health.

This is deliberately distinct from the ``audit_logs`` table: audit logs answer
"who did what" (a security/compliance record), whereas these metrics answer
"how is the system performing" (throughput, latency, backlog, failure rates).

What's exposed
--------------
API process (``GET /metrics`` on the FastAPI app):
  * ``http_requests_total{method,path,status}`` / ``http_request_duration_seconds``
    — request count + latency, labelled by *route template* (low cardinality).
  * ``workflow_runs{status}`` — current WorkflowRun count per status (live DB query).
  * ``celery_queue_messages{queue}`` — broker backlog, read from RabbitMQ's
    management API (best-effort; skipped if unreachable).

Celery worker process (its own exporter on ``WORKER_METRICS_PORT``):
  * ``node_executions_total{node_type,status}`` / ``node_execution_duration_seconds{node_type}``
    — per-node-type execution count + latency.
  * ``node_failures_total{node_type}`` — failures, by node type.

Why two exposition endpoints?  The API and the workers are separate processes
(separate containers), so each exposes the metrics it actually records and
Prometheus scrapes both. Worker metrics use prometheus_client's *multiprocess*
mode (``PROMETHEUS_MULTIPROC_DIR``) so a single exporter in the worker's main
process aggregates values recorded across all prefork child processes.
"""

from __future__ import annotations

import os

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
    multiprocess,
    start_http_server,
)
from prometheus_client.core import GaugeMetricFamily

from app.core.logging import get_logger

logger = get_logger(__name__)

# True inside the Celery worker containers, where PROMETHEUS_MULTIPROC_DIR points
# at a shared (tmpfs) directory so forked task processes can pool their metrics.
_MULTIPROC = bool(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))

# Latency buckets (seconds) sized for both fast HTTP calls and slower node work
# (HTTP requests, OCR, email) that can take several seconds.
_DURATION_BUCKETS = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0,
)

# --------------------------------------------------------------------------- #
# HTTP metrics (recorded in the API process)
# --------------------------------------------------------------------------- #
HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests processed, by method, route template and status code.",
    ["method", "path", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds, by method and route template.",
    ["method", "path"],
    buckets=_DURATION_BUCKETS,
)

# --------------------------------------------------------------------------- #
# Node execution metrics (recorded in the Celery worker processes)
# --------------------------------------------------------------------------- #
NODE_EXECUTIONS = Counter(
    "node_executions_total",
    "Total node executions that reached a terminal state, by node type and status.",
    ["node_type", "status"],
)
NODE_EXECUTION_DURATION = Histogram(
    "node_execution_duration_seconds",
    "Node execution latency in seconds (single attempt), by node type.",
    ["node_type"],
    buckets=_DURATION_BUCKETS,
)
NODE_FAILURES = Counter(
    "node_failures_total",
    "Total node executions that ended in failure, by node type.",
    ["node_type"],
)


def observe_http_request(
    method: str, path: str, status_code: int, duration_seconds: float
) -> None:
    """Record one completed HTTP request (call from the API middleware)."""
    HTTP_REQUESTS.labels(method=method, path=path, status=str(status_code)).inc()
    HTTP_REQUEST_DURATION.labels(method=method, path=path).observe(duration_seconds)


def observe_node_execution(
    node_type: str, status: str, duration_seconds: float | None
) -> None:
    """Record one terminal node execution (call from the worker/orchestrator)."""
    node_type = node_type or "unknown"
    NODE_EXECUTIONS.labels(node_type=node_type, status=status).inc()
    if duration_seconds is not None:
        NODE_EXECUTION_DURATION.labels(node_type=node_type).observe(duration_seconds)
    if status == "failed":
        NODE_FAILURES.labels(node_type=node_type).inc()


# --------------------------------------------------------------------------- #
# Live-state collector (API process): queried fresh on every scrape.
# --------------------------------------------------------------------------- #
class SystemStateCollector:
    """Emits gauges that are cheaper to read on demand than to track continuously:
    WorkflowRun counts by status (from Postgres) and broker queue depth (from
    RabbitMQ's management API). Both are best-effort — a failure to read one must
    never fail the whole scrape."""

    def collect(self):
        yield self._workflow_runs()
        queue_family = self._celery_queue_messages()
        if queue_family is not None:
            yield queue_family

    def _workflow_runs(self) -> GaugeMetricFamily:
        family = GaugeMetricFamily(
            "workflow_runs",
            "Current number of workflow runs in each status.",
            labels=["status"],
        )
        from app.models.workflow_run import RunStatus, WorkflowRun

        counts: dict[str, int] = {s.value: 0 for s in RunStatus}
        try:
            from sqlalchemy import func, select

            from app.db.sync_session import SyncSessionLocal

            with SyncSessionLocal() as session:
                rows = session.execute(
                    select(WorkflowRun.status, func.count()).group_by(WorkflowRun.status)
                ).all()
            for status, count in rows:
                key = status.value if hasattr(status, "value") else str(status)
                counts[key] = int(count)
        except Exception as exc:  # noqa: BLE001 - never break a scrape on a DB hiccup
            # Concise (no traceback): this can fire every scrape interval.
            logger.warning("metrics.workflow_runs_query_failed", error=str(exc))

        for status, count in counts.items():
            family.add_metric([status], count)
        return family

    def _celery_queue_messages(self) -> GaugeMetricFamily | None:
        family = GaugeMetricFamily(
            "celery_queue_messages",
            "Number of messages currently queued on the broker, by queue.",
            labels=["queue"],
        )
        try:
            import httpx

            from app.core.config import settings

            vhost = settings.RABBITMQ_VHOST or "/"
            # "/" must be percent-encoded as %2F in the management API path.
            vhost_enc = "%2F" if vhost == "/" else vhost.replace("/", "%2F")
            url = f"{settings.RABBITMQ_MANAGEMENT_URL.rstrip('/')}/api/queues/{vhost_enc}"
            resp = httpx.get(
                url,
                auth=(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
                timeout=2.0,
            )
            resp.raise_for_status()
            for queue in resp.json():
                name = queue.get("name")
                if not name:
                    continue
                messages = queue.get("messages")
                if messages is None:
                    messages = queue.get("messages_ready", 0)
                family.add_metric([name], float(messages))
        except Exception as exc:  # noqa: BLE001 - RabbitMQ mgmt API optional/unreachable
            # Concise (no traceback): this can fire every scrape interval.
            logger.warning("metrics.queue_depth_query_failed", error=str(exc))
            return None
        return family


_api_collectors_registered = False


def register_api_collectors() -> None:
    """Register the live-state collector on the default registry (API only).
    Idempotent so repeated startup calls (e.g. reload) don't double-register."""
    global _api_collectors_registered
    if _api_collectors_registered:
        return
    REGISTRY.register(SystemStateCollector())
    _api_collectors_registered = True


def render_latest() -> tuple[bytes, str]:
    """Return (body, content_type) for the API's ``GET /metrics`` response."""
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


# --------------------------------------------------------------------------- #
# Worker exporter
# --------------------------------------------------------------------------- #
def start_worker_metrics_server(port: int) -> None:
    """Start the Celery worker's Prometheus exporter (call once, main process).

    In multiprocess mode the exporter serves a registry backed by a
    ``MultiProcessCollector`` that aggregates the mmap files written by every
    forked task process; otherwise it serves the normal in-process registry.
    """
    if _MULTIPROC:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
    else:
        registry = REGISTRY
    start_http_server(port, registry=registry)
    logger.info("metrics.worker_exporter_started", port=port, multiprocess=_MULTIPROC)


def mark_worker_process_dead(pid: int) -> None:
    """Clean up a finished worker child's metric files (multiprocess mode)."""
    if _MULTIPROC:
        multiprocess.mark_process_dead(pid)
