"""Redis pub/sub for real-time workflow run events.

Every node/run status change publishes a small JSON message to the channel
``run:{run_id}``. A WebSocket server (next step) will subscribe to these channels
and relay them to browsers. Publishing is best-effort: a Redis failure must never
break execution/orchestration, so errors are swallowed (logged).

Event ``type`` distinguishes the two kinds:
  * ``node_status`` — a NodeExecution changed state
      {type, node_id, status, retry_count?, output_summary?, error?, timestamp}
  * ``run_status``  — the WorkflowRun changed state
      {type, status, error?, timestamp}
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import redis

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# One shared connection pool per process; publish is cheap and thread-safe.
_client: redis.Redis | None = None


def _get_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _client


def run_channel(run_id: Any) -> str:
    return f"run:{run_id}"


def publish_run_event(run_id: Any, event: dict[str, Any]) -> None:
    """Publish a single event (JSON) to the run's channel. Best-effort."""
    if settings.inline_execution:
        # Run/node state is already persisted in Postgres. The Vercel frontend
        # polls that canonical state instead of requiring a Redis pub/sub server.
        return
    payload = dict(event)
    payload.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    try:
        message = json.dumps(payload, default=str)
        _get_client().publish(run_channel(run_id), message)
    except Exception:  # noqa: BLE001 - never let event publishing break execution
        logger.warning("events.publish_failed", run_id=str(run_id), exc_info=True)


def _summarize_output(output: dict[str, Any] | None) -> Any:
    """Compact, human-friendly summary of a node's output for the event stream."""
    if not isinstance(output, dict):
        return None
    if "status_code" in output:  # HTTP node
        return {"status_code": output.get("status_code")}
    if "char_count" in output:  # OCR node
        summary: dict[str, Any] = {"char_count": output.get("char_count")}
        if output.get("page_count") is not None:
            summary["page_count"] = output.get("page_count")
        return summary
    if output.get("file_key"):  # File Upload node
        return {"file_key": output.get("file_key")}
    if output.get("placeholder"):
        return {"placeholder": True}
    return None


def publish_node_status(
    run_id: Any,
    node_id: str,
    status: str,
    *,
    retry_count: int | None = None,
    output: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    event: dict[str, Any] = {
        "type": "node_status",
        "node_id": node_id,
        "status": status,
    }
    if retry_count is not None:
        event["retry_count"] = retry_count
    summary = _summarize_output(output)
    if summary is not None:
        event["output_summary"] = summary
    if error:
        event["error"] = error
    publish_run_event(run_id, event)


def publish_run_status(
    run_id: Any,
    status: str,
    *,
    error: str | None = None,
) -> None:
    event: dict[str, Any] = {"type": "run_status", "status": status}
    if error:
        event["error"] = error
    publish_run_event(run_id, event)
