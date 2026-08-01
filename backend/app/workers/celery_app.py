from celery import Celery
from celery.signals import (
    setup_logging,
    task_postrun,
    task_prerun,
    worker_init,
    worker_process_init,
    worker_process_shutdown,
)

from app.core.config import settings
from app.core.logging import bind_contextvars, clear_contextvars, configure_logging

celery_app = Celery(
    "workflow_platform",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    # Task modules are imported so the worker registers them on startup.
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    # On Vercel there is no always-on worker or broker. Eager mode preserves the
    # existing orchestration semantics while executing bounded demo workflows
    # inside the API invocation.
    task_always_eager=settings.inline_execution,
    task_eager_propagates=True,
    task_store_eager_result=False,
    task_track_started=True,
    result_expires=3600,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # Celery beat: fire the scheduled-trigger scan once a minute. A dedicated
    # `beat` process (see docker-compose) publishes this; the worker executes it.
    beat_schedule={
        "scheduler-tick-every-minute": {
            "task": "scheduler_tick",
            "schedule": 60.0,
        }
    },
)


@setup_logging.connect
def _configure_celery_logging(**_kwargs) -> None:
    """Stop Celery from installing its own handlers; use our JSON config instead
    so worker/beat logs match the API's format and pick up bound context."""
    configure_logging()


@worker_process_init.connect
def _init_worker_process(**_kwargs) -> None:
    """Each prefork worker process is a fresh interpreter — configure logging in
    every one."""
    configure_logging()


@task_prerun.connect
def _bind_task_context(task_id=None, task=None, **_kwargs) -> None:
    """Bind the Celery task id/name so every log line emitted while the task runs
    is tagged with them. Cleared in ``task_postrun``. run_id / node_id are bound
    by the task bodies themselves (they know their arguments)."""
    clear_contextvars()
    bind_contextvars(
        task_id=task_id,
        task_name=getattr(task, "name", None),
    )


@task_postrun.connect
def _clear_task_context(**_kwargs) -> None:
    """Reset context so ids never leak into the next task on this worker."""
    clear_contextvars()


@worker_init.connect
def _start_metrics_exporter(**_kwargs) -> None:
    """Start the worker's Prometheus exporter once, in the main worker process.
    In multiprocess mode it aggregates metrics from all prefork children."""
    from app.core.metrics import start_worker_metrics_server

    try:
        start_worker_metrics_server(settings.WORKER_METRICS_PORT)
    except OSError:  # noqa: BLE001 - e.g. port already bound; don't kill the worker
        pass


@worker_process_shutdown.connect
def _cleanup_process_metrics(pid=None, **_kwargs) -> None:
    """When a prefork child exits, drop its multiprocess metric files."""
    if pid is not None:
        from app.core.metrics import mark_worker_process_dead

        mark_worker_process_dead(pid)
