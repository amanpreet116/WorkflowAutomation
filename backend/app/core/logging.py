"""Shared structured-logging configuration (structlog, JSON output).

Every log line emitted by the FastAPI app *and* the Celery workers goes through
structlog and is rendered as a single line of JSON. Each record carries at least
a ``timestamp`` (ISO-8601, UTC), ``level``, ``logger`` (the logger name), and the
``event`` message.

Correlation identifiers are carried on structlog's contextvars and merged into
*every* log line emitted while they are bound, so a single workflow run's full
trail can be grep'd / filtered across both API and worker logs:

  * ``request_id`` — one per incoming HTTP request (bound by the FastAPI
    middleware in :mod:`app.main`).
  * ``run_id`` / ``node_id`` — bound while a Celery task orchestrates or executes
    a workflow run / node (see :mod:`app.workers.tasks`).
  * ``task_id`` / ``task_name`` — bound per Celery task via worker signals (see
    :mod:`app.workers.celery_app`).

Because these live in contextvars, they propagate correctly across ``await``
boundaries in the async API and are isolated per request / per task.

The configuration also routes the standard library ``logging`` module through the
same JSON formatter, so logs from third-party libraries (uvicorn, celery,
sqlalchemy, ...) come out in the same shape and pick up the bound context too.
Call :func:`configure_logging` exactly once per process at startup.
"""

from __future__ import annotations

import logging
import sys

import structlog

# Re-export the contextvars helpers so callers import them from one place.
from structlog.contextvars import (  # noqa: F401
    bind_contextvars,
    bound_contextvars,
    clear_contextvars,
    unbind_contextvars,
)

_configured = False


def _shared_processors() -> list:
    """Processors applied to BOTH structlog-native and stdlib log records.

    ``merge_contextvars`` is what pulls request_id / run_id / node_id / task_id
    (bound elsewhere) into every line.
    """
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]


def configure_logging(level: str | int = "INFO") -> None:
    """Configure structlog + stdlib logging for JSON output. Idempotent.

    Safe to call from multiple entry points (API startup, Celery worker/beat
    init); only the first call takes effect.
    """
    global _configured
    if _configured:
        return

    if isinstance(level, str):
        level = logging.getLevelName(level.upper())

    shared = _shared_processors()

    # structlog-native loggers hand their event dict off to the stdlib
    # ProcessorFormatter (below) for the final rendering pass.
    structlog.configure(
        processors=[
            *shared,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.StackInfoRenderer(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    # Single formatter that renders both structlog records and "foreign" stdlib
    # records (uvicorn/celery/sqlalchemy/...) as JSON with the same shape.
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a structlog logger. Prefer ``get_logger(__name__)`` per module."""
    return structlog.get_logger(name)
