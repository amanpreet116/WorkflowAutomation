from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "workflow_platform",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    # Task modules are imported so the worker registers them on startup.
    include=["app.workers.tasks"],
)

celery_app.conf.update(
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
