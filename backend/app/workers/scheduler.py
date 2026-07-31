"""Scheduled-trigger scanner (runs in the Celery worker, driven by Celery beat).

Celery beat publishes ``scheduler_tick`` once a minute. The tick scans every
non-archived workflow for a Scheduled Task node carrying an *active* cron
expression, and — for each one whose cron matches the current minute — triggers a
run via the shared :func:`app.services.run_service.trigger_run_sync` (the exact
same path the manual ``POST /workflows/{id}/run`` uses, including the dispatch
lock).

Two guards prevent duplicates:
  * a per-workflow, per-minute Redis "fired" marker (``SET NX``) so the same
    workflow is triggered at most once per minute even if the tick overlaps; and
  * the shared dispatch lock inside ``trigger_run_sync``, which makes a scheduled
    trigger and a manual trigger of the same workflow mutually exclusive (the
    loser gets a RunConflict, i.e. the 409 a manual caller would see).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from croniter import croniter
from sqlalchemy import select

from app.core.logging import get_logger
from app.db.sync_session import SyncSessionLocal
from app.models.workflow import Workflow, WorkflowStatus
from app.services import run_service
from app.services.locks import _client_sync

logger = get_logger(__name__)

# The per-minute marker lives a little longer than a minute so a tick that runs a
# few seconds late still sees it.
_FIRED_TTL_SECONDS = 90


def _is_scheduled_task(node: dict[str, Any]) -> bool:
    node_type = str(node.get("type") or "").lower()
    if node_type == "scheduled_task":
        return True
    data = node.get("data") or {}
    return (
        isinstance(data, dict)
        and str(data.get("kind") or "").lower() == "scheduled_task"
    )


def _node_config(node: dict[str, Any]) -> dict[str, Any]:
    data = node.get("data") or {}
    if isinstance(data, dict) and isinstance(data.get("config"), dict):
        return data["config"]
    return data if isinstance(data, dict) else {}


def active_cron(graph_json: dict[str, Any] | None) -> str | None:
    """Return the cron expression of the first active Scheduled Task node, if any.

    A schedule is "active" when it has a non-empty ``cron`` and ``active`` is not
    explicitly ``False`` (defaults to on when a cron is set).
    """
    graph = graph_json or {}
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict) or not _is_scheduled_task(node):
            continue
        config = _node_config(node)
        cron = config.get("cron")
        if not isinstance(cron, str) or not cron.strip():
            continue
        if config.get("active") is False:
            continue
        cron = cron.strip()
        if croniter.is_valid(cron):
            return cron
    return None


def _claim_minute_slot(workflow_id: uuid.UUID, now: datetime) -> bool:
    """Reserve this workflow's trigger for the current minute. Returns True only
    for the first caller in the minute (idempotency across overlapping ticks)."""
    key = f"sched:fired:{workflow_id}:{now.strftime('%Y%m%d%H%M')}"
    client = _client_sync()
    try:
        return bool(client.set(key, "1", nx=True, px=_FIRED_TTL_SECONDS * 1000))
    except Exception:  # noqa: BLE001 - if Redis is down, don't trigger blindly
        logger.warning(
            "scheduler.slot_claim_failed", workflow_id=str(workflow_id), exc_info=True
        )
        return False
    finally:
        client.close()


def run_scheduler_tick(now: datetime | None = None) -> dict[str, int]:
    """Scan workflows and trigger any whose schedule is due this minute.

    Returns a small summary dict (useful for logging / tests).
    """
    now = now or datetime.now(timezone.utc)
    triggered = 0
    conflicts = 0
    invalid = 0
    scanned = 0

    with SyncSessionLocal() as session:
        workflows = list(
            session.execute(
                select(Workflow).where(Workflow.status != WorkflowStatus.archived)
            ).scalars()
        )
        # Extract just what we need before closing the session.
        candidates: list[tuple[uuid.UUID, str]] = []
        for wf in workflows:
            cron = active_cron(wf.graph_json)
            if cron is not None:
                candidates.append((wf.id, cron))

    for workflow_id, cron in candidates:
        scanned += 1
        try:
            if not croniter.match(cron, now):
                continue
        except (ValueError, KeyError):
            logger.warning(
                "scheduler.invalid_cron", cron=cron, workflow_id=str(workflow_id)
            )
            continue

        # Only the first tick in this minute for this workflow proceeds.
        if not _claim_minute_slot(workflow_id, now):
            continue

        try:
            run_id = run_service.trigger_run_sync(workflow_id)
            triggered += 1
            logger.info(
                "scheduler.trigger_fired",
                workflow_id=str(workflow_id),
                run_id=str(run_id),
                cron=cron,
            )
        except run_service.RunConflict:
            conflicts += 1
            logger.info(
                "scheduler.trigger_skipped",
                workflow_id=str(workflow_id),
                reason="dispatch_in_progress",
            )
        except run_service.RunValidationError as exc:
            invalid += 1
            logger.warning(
                "scheduler.trigger_skipped",
                workflow_id=str(workflow_id),
                reason="invalid_graph",
                errors=exc.errors,
            )
        except run_service.RunNotFound:
            pass
        except Exception:  # noqa: BLE001 - one bad workflow must not kill the tick
            logger.exception(
                "scheduler.trigger_errored", workflow_id=str(workflow_id)
            )

    return {
        "scanned": scanned,
        "triggered": triggered,
        "conflicts": conflicts,
        "invalid": invalid,
    }
