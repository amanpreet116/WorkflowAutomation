"""Workflow run orchestration (synchronous — runs inside Celery workers).

Turns a triggered WorkflowRun into level-by-level dispatched Celery tasks using
``topological_sort``. Execution levels are recomputed deterministically from the
workflow's ``graph_json`` on each step, so no plan needs to be persisted.

Dispatch is dependency-aware: a node is only dispatched once ALL of its direct
predecessors have succeeded. If a predecessor failed (or was skipped), the node
is marked ``skipped`` and its own dependents cascade-skip too. A single node
failure therefore only stops its downstream subtree — independent branches keep
running.

Retries: each executor task retries transient failures (network errors, timeouts,
5xx) up to ``max_retries`` times with exponential backoff via Celery's built-in
``self.retry``. ``NodeExecution.retry_count`` is incremented on each retry. Once
retries are exhausted (or the failure is permanent), the node is marked ``failed``.

Concurrency: every node status transition is an atomic conditional UPDATE
(``pending -> X`` only). Duplicate advancement attempts from parallel task
completions simply claim zero rows, so each node is dispatched/skipped exactly
once.
"""

from __future__ import annotations

import random
import time
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.metrics import observe_node_execution
from app.db.sync_session import SyncSessionLocal
from app.models.workflow import Workflow, WorkflowVersion
from app.models.workflow_run import NodeExecution, RunStatus, WorkflowRun
from app.services.dag import DagValidationError, topological_sort
from app.services.events import publish_node_status, publish_run_status

logger = get_logger(__name__)

_TERMINAL = {
    RunStatus.succeeded,
    RunStatus.failed,
    RunStatus.cancelled,
    RunStatus.skipped,
}

# Exponential backoff base (seconds): retry N waits BASE * 2**N.
_RETRY_BACKOFF_BASE = 2.0

_SKIP_MESSAGE = "Skipped: an upstream dependency failed or was skipped."


# --------------------------------------------------------------------------- #
# Graph helpers
# --------------------------------------------------------------------------- #
def _graph_for_run(session: Session, run: WorkflowRun) -> dict:
    if run.workflow_version_id is not None:
        version = session.get(WorkflowVersion, run.workflow_version_id)
        if version is not None:
            return version.graph_json or {}
    workflow = session.get(Workflow, run.workflow_id)
    return (workflow.graph_json if workflow else {}) or {}


def _node_index(graph: dict) -> dict[str, dict]:
    return {n.get("id"): n for n in (graph.get("nodes") or []) if n.get("id")}


def _predecessors(graph: dict) -> dict[str, set[str]]:
    """Map each node id -> set of direct predecessor ids (existing nodes only)."""
    node_ids = {n.get("id") for n in (graph.get("nodes") or []) if n.get("id")}
    preds: dict[str, set[str]] = {nid: set() for nid in node_ids}
    for edge in graph.get("edges") or []:
        source, target = edge.get("source"), edge.get("target")
        if source in node_ids and target in node_ids:
            preds[target].add(source)
    return preds


def _node_kind(node: dict) -> str:
    """Resolve a node's logical kind from its React Flow type or data.kind."""
    node_type = str(node.get("type") or "").lower()
    if node_type and node_type != "generic" and node_type != "default":
        return node_type
    data = node.get("data") or {}
    if isinstance(data, dict):
        return str(data.get("kind") or "").lower()
    return ""


def _is_http_request(node: dict) -> bool:
    return _node_kind(node) == "http_request"


def _is_file_upload(node: dict) -> bool:
    return _node_kind(node) == "file_upload"


def _is_ocr(node: dict) -> bool:
    return _node_kind(node) == "ocr"


def _is_email_notification(node: dict) -> bool:
    return _node_kind(node) == "email_notification"


def _node_config(node: dict) -> dict:
    """Node config lives under ``data.config``; fall back to ``data`` itself."""
    data = node.get("data") or {}
    if isinstance(data, dict) and isinstance(data.get("config"), dict):
        return data["config"]
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# Status helpers (all transitions are atomic pending -> X claims)
# --------------------------------------------------------------------------- #
def _claim(
    session: Session,
    run_id: uuid.UUID,
    node_id: str,
    new_status: RunStatus,
    *,
    error: str | None = None,
) -> bool:
    """Atomically transition a node from pending -> new_status. Returns True if
    this call is the one that made the transition."""
    values: dict = {"status": new_status}
    if new_status == RunStatus.running:
        values["started_at"] = func.now()
    if new_status in (RunStatus.cancelled, RunStatus.skipped):
        values["finished_at"] = func.now()
        if error is not None:
            values["error"] = error

    result = session.execute(
        update(NodeExecution)
        .where(
            NodeExecution.run_id == run_id,
            NodeExecution.node_id == node_id,
            NodeExecution.status == RunStatus.pending,
        )
        .values(**values)
        .returning(NodeExecution.id)
        .execution_options(synchronize_session=False)
    )
    return result.first() is not None


def _statuses(
    session: Session, run_id: uuid.UUID, node_ids: set[str] | list[str]
) -> list[RunStatus]:
    node_ids = list(node_ids)
    if not node_ids:
        return []
    return list(
        session.execute(
            select(NodeExecution.status).where(
                NodeExecution.run_id == run_id,
                NodeExecution.node_id.in_(node_ids),
            )
        ).scalars()
    )


def _all_terminal(session: Session, run_id: uuid.UUID, node_ids: list[str]) -> bool:
    statuses = _statuses(session, run_id, node_ids)
    return len(statuses) >= len(node_ids) and all(s in _TERMINAL for s in statuses)


def _upstream_blocked(
    session: Session, run_id: uuid.UUID, upstream_ids: set[str]
) -> bool:
    """A node is blocked if any direct predecessor did not succeed."""
    if not upstream_ids:
        return False
    statuses = _statuses(session, run_id, upstream_ids)
    if len(statuses) < len(upstream_ids):
        return True
    return any(s != RunStatus.succeeded for s in statuses)


def _collect_upstream_outputs(
    session: Session, run_id: uuid.UUID, upstream_ids: set[str]
) -> dict[str, dict]:
    if not upstream_ids:
        return {}
    rows = session.execute(
        select(NodeExecution.node_id, NodeExecution.output_data).where(
            NodeExecution.run_id == run_id,
            NodeExecution.node_id.in_(list(upstream_ids)),
        )
    ).all()
    return {node_id: (output or {}) for node_id, output in rows}


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #
def _enqueue_node(
    session: Session,
    run_id: uuid.UUID,
    node: dict,
    upstream_ids: set[str],
) -> None:
    """Route a claimed node to its executor task based on node type."""
    # Imported lazily to avoid a circular import (tasks -> orchestrator -> tasks).
    from app.workers.tasks import (
        execute_email_node,
        execute_file_upload_node,
        execute_http_request_node,
        execute_node_placeholder,
        execute_ocr_node,
    )

    node_id = node["id"]
    if _is_http_request(node):
        upstream_outputs = _collect_upstream_outputs(session, run_id, upstream_ids)
        execute_http_request_node.delay(
            str(run_id), node_id, _node_config(node), upstream_outputs
        )
    elif _is_email_notification(node):
        upstream_outputs = _collect_upstream_outputs(session, run_id, upstream_ids)
        execute_email_node.delay(
            str(run_id), node_id, _node_config(node), upstream_outputs
        )
    elif _is_file_upload(node):
        # The file was uploaded client-side before the run; the executor just
        # passes the stored key/metadata downstream.
        execute_file_upload_node.delay(str(run_id), node_id, _node_config(node))
    elif _is_ocr(node):
        upstream_outputs = _collect_upstream_outputs(session, run_id, upstream_ids)
        execute_ocr_node.delay(
            str(run_id), node_id, _node_config(node), upstream_outputs
        )
    else:
        execute_node_placeholder.delay(str(run_id), node_id)


def _dispatch_from(
    session: Session,
    run_id: uuid.UUID,
    graph: dict,
    levels: list[list[str]],
    start_index: int,
) -> None:
    """Dispatch runnable nodes starting at ``start_index``, skipping blocked ones.

    Stops as soon as it dispatches real work (the resulting task completions will
    drive further advancement). If a whole level resolves to skips with nothing
    left running, it continues to the next level; if nothing is ever dispatched,
    the run is finalized.
    """
    preds = _predecessors(graph)
    nodes = _node_index(graph)

    for index in range(start_index, len(levels)):
        level = levels[index]
        to_enqueue: list[tuple[dict, set[str]]] = []
        skipped: list[str] = []

        for node_id in level:
            upstream_ids = preds.get(node_id, set())
            if _upstream_blocked(session, run_id, upstream_ids):
                if _claim(
                    session, run_id, node_id, RunStatus.skipped, error=_SKIP_MESSAGE
                ):
                    skipped.append(node_id)
            elif _claim(session, run_id, node_id, RunStatus.running):
                to_enqueue.append((nodes.get(node_id, {"id": node_id}), upstream_ids))

        session.commit()

        # Publish the (now committed) status transitions before enqueueing tasks,
        # so a node's "running" event always precedes its terminal event.
        for node, _ in to_enqueue:
            publish_node_status(run_id, node["id"], RunStatus.running.value)
        for node_id in skipped:
            publish_node_status(
                run_id, node_id, RunStatus.skipped.value, error=_SKIP_MESSAGE
            )

        for node, upstream_ids in to_enqueue:
            _enqueue_node(session, run_id, node, upstream_ids)

        if to_enqueue:
            # Real work dispatched; its completion will advance the run.
            return
        if not _all_terminal(session, run_id, level):
            # Another concurrent caller dispatched this level; let it drive on.
            return
        # Whole level skipped — keep cascading to the next level.

    _finalize_run(session, run_id)


def _finalize_run(session: Session, run_id: uuid.UUID) -> None:
    run = session.get(WorkflowRun, run_id)
    if run is None or run.status in _TERMINAL:
        return
    statuses = _statuses(session, run_id, _all_node_ids(session, run_id))
    # Run fails if any node failed; otherwise it succeeded (skipped nodes, which
    # only occur downstream of a failure, don't by themselves count as success
    # or failure — but a failure upstream will already have set the verdict).
    if any(s == RunStatus.failed for s in statuses):
        run.status = RunStatus.failed
        run.error_message = "One or more nodes failed during execution."
    else:
        run.status = RunStatus.succeeded
    run.finished_at = func.now()
    session.commit()
    logger.info("run.finished", status=run.status.value)
    publish_run_status(run_id, run.status.value, error=run.error_message)


def _all_node_ids(session: Session, run_id: uuid.UUID) -> list[str]:
    return list(
        session.execute(
            select(NodeExecution.node_id).where(NodeExecution.run_id == run_id)
        ).scalars()
    )


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #
def start_run(run_id_str: str) -> None:
    """Create NodeExecution rows and dispatch level 0."""
    run_id = uuid.UUID(run_id_str)
    with SyncSessionLocal() as session:
        run = session.get(WorkflowRun, run_id)
        if run is None or run.status != RunStatus.pending:
            return

        graph = _graph_for_run(session, run)
        try:
            levels = topological_sort(graph)
        except DagValidationError as exc:
            run.status = RunStatus.failed
            run.error_message = f"Invalid graph: {exc}"
            run.finished_at = func.now()
            session.commit()
            logger.warning("run.invalid_graph", error=str(exc))
            publish_run_status(run_id, run.status.value, error=run.error_message)
            return

        for level in levels:
            for node_id in level:
                session.add(
                    NodeExecution(
                        run_id=run_id,
                        node_id=node_id,
                        status=RunStatus.pending,
                        input_data={},
                    )
                )
        run.status = RunStatus.running
        run.started_at = func.now()
        session.commit()
        logger.info(
            "run.started",
            levels=len(levels),
            node_count=sum(len(level) for level in levels),
        )
        publish_run_status(run_id, RunStatus.running.value)

        if not levels:
            # Empty workflow — nothing to run.
            run.status = RunStatus.succeeded
            run.finished_at = func.now()
            session.commit()
            logger.info("run.finished", status=run.status.value, reason="empty")
            publish_run_status(run_id, run.status.value)
            return

        _dispatch_from(session, run_id, graph, levels, 0)


def execute_node(task, run_id_str: str, node_id: str) -> None:
    """Placeholder node execution: sleep, then succeed. Retry-aware for
    uniformity, though the placeholder never raises transient errors."""

    def attempt() -> dict:
        # Simulate work WITHOUT holding a DB connection.
        time.sleep(random.uniform(1.0, 2.0))
        return {
            "placeholder": True,
            "message": f"Node '{node_id}' completed (placeholder).",
        }

    _execute_with_retry(task, run_id_str, node_id, attempt)


def execute_http_request(
    task,
    run_id_str: str,
    node_id: str,
    node_config: dict,
    upstream_outputs: dict,
) -> None:
    """Real HTTP Request node execution with retry on transient failures."""
    from app.workers.nodes.http_request import execute as run_http

    def attempt() -> dict:
        # Perform the request WITHOUT holding a DB connection across network I/O.
        return run_http(node_config or {}, upstream_outputs or {})

    _execute_with_retry(
        task,
        run_id_str,
        node_id,
        attempt,
        input_data={"config": node_config, "upstream_outputs": upstream_outputs},
    )


def execute_ocr(
    task,
    run_id_str: str,
    node_id: str,
    node_config: dict,
    upstream_outputs: dict,
) -> None:
    """OCR node: download the upstream file and extract its text with retry on
    transient failures (storage hiccups, missing engine)."""
    from app.workers.nodes.ocr import execute as run_ocr

    def attempt() -> dict:
        # Download + OCR WITHOUT holding a DB connection across the work.
        return run_ocr(node_config or {}, upstream_outputs or {})

    _execute_with_retry(
        task,
        run_id_str,
        node_id,
        attempt,
        input_data={"config": node_config, "upstream_outputs": upstream_outputs},
    )


def execute_email(
    task,
    run_id_str: str,
    node_id: str,
    node_config: dict,
    upstream_outputs: dict,
) -> None:
    """Email Notification node: send a templated email and retry on transient
    SMTP/network failures."""
    from app.workers.nodes.email_notification import execute as run_email

    def attempt() -> dict:
        return run_email(node_config or {}, upstream_outputs or {})

    _execute_with_retry(
        task,
        run_id_str,
        node_id,
        attempt,
        input_data={"config": node_config, "upstream_outputs": upstream_outputs},
    )


def execute_file_upload(task, run_id_str: str, node_id: str, node_config: dict) -> None:
    """File Upload node: the bytes were already uploaded to MinIO client-side, so
    this executor simply emits the stored ``file_key`` + metadata as its output
    for downstream nodes (OCR, AI, HTTP, ...) to consume via ``upstream_outputs``.
    Downstream executors call ``storage.download_bytes(file_key)`` when they need
    the actual content."""

    def attempt() -> dict:
        config = node_config or {}
        file_key = config.get("file_key")
        if not file_key:
            # No file configured — retrying won't help.
            raise ValueError("File Upload node has no file configured.")
        return {
            "file_key": file_key,
            "filename": config.get("filename"),
            "size": config.get("size"),
            "content_type": config.get("content_type"),
        }

    _execute_with_retry(
        task, run_id_str, node_id, attempt, input_data={"config": node_config}
    )


def _execute_with_retry(
    task,
    run_id_str: str,
    node_id: str,
    attempt,
    *,
    input_data: dict | None = None,
) -> None:
    """Run one attempt of a node executor and handle success / retry / failure.

    ``attempt`` returns the node's output dict on success, or raises. Exceptions
    carrying a truthy ``transient`` attribute are retried (with exponential
    backoff) up to the task's ``max_retries``; ``retry_count`` is bumped each
    retry. Permanent failures — and transient ones after retries are exhausted —
    mark the node ``failed``. Success marks it ``succeeded``. Either terminal
    outcome then advances the run.
    """
    run_id = uuid.UUID(run_id_str)
    start = time.perf_counter()

    try:
        output = attempt()
    except Exception as exc:  # noqa: BLE001 - classified into transient/permanent
        duration = time.perf_counter() - start
        transient = bool(getattr(exc, "transient", False))
        output = getattr(exc, "output", None) or None
        error = str(exc) or exc.__class__.__name__
        max_retries = task.max_retries or 0

        if transient and task.request.retries < max_retries:
            _bump_retry_count(run_id, node_id, error)
            countdown = _RETRY_BACKOFF_BASE * (2 ** task.request.retries)
            # Raises celery.exceptions.Retry, which propagates out of the task.
            raise task.retry(exc=exc, countdown=countdown)

        _finish_node(
            run_id,
            node_id,
            RunStatus.failed,
            output=output,
            error=error,
            input_data=input_data,
            duration=duration,
        )
        return

    duration = time.perf_counter() - start
    _finish_node(
        run_id,
        node_id,
        RunStatus.succeeded,
        output=output,
        error=None,
        input_data=input_data,
        duration=duration,
    )


def _bump_retry_count(run_id: uuid.UUID, node_id: str, error: str) -> None:
    """Increment retry_count and record the latest error; node stays running."""
    with SyncSessionLocal() as session:
        row = session.execute(
            update(NodeExecution)
            .where(
                NodeExecution.run_id == run_id,
                NodeExecution.node_id == node_id,
            )
            .values(retry_count=NodeExecution.retry_count + 1, error=error)
            .returning(NodeExecution.retry_count)
            .execution_options(synchronize_session=False)
        ).first()
        session.commit()

    new_count = row[0] if row else None
    logger.warning("node.retry", retry_count=new_count, error=error)
    # A retry keeps the node in "running"; retry_count + error mark it as a retry.
    publish_node_status(
        run_id,
        node_id,
        RunStatus.running.value,
        retry_count=new_count,
        error=error,
    )


def _resolve_node_type(session: Session, run_id: uuid.UUID, node_id: str) -> str:
    """Best-effort lookup of a node's logical type (for metric labels)."""
    run = session.get(WorkflowRun, run_id)
    if run is None:
        return "unknown"
    node = _node_index(_graph_for_run(session, run)).get(node_id)
    if node is None:
        return "unknown"
    return _node_kind(node) or "unknown"


def _finish_node(
    run_id: uuid.UUID,
    node_id: str,
    status: RunStatus,
    *,
    output: dict | None,
    error: str | None,
    input_data: dict | None,
    duration: float | None = None,
) -> None:
    with SyncSessionLocal() as session:
        node = _load_node(session, run_id, node_id)
        if node is None:
            return
        node.status = status
        node.output_data = output
        node.error = error
        if input_data is not None:
            node.input_data = input_data
        node.finished_at = func.now()
        if node.started_at is None:
            node.started_at = func.now()
        retry_count = node.retry_count
        node_type = _resolve_node_type(session, run_id, node_id)
        session.commit()

        # Operational metrics: count + latency per node type, failures per type.
        observe_node_execution(node_type, status.value, duration)

        if status == RunStatus.failed:
            logger.warning(
                "node.finished",
                node_type=node_type,
                status=status.value,
                retry_count=retry_count,
                error=error,
            )
        else:
            logger.info(
                "node.finished",
                node_type=node_type,
                status=status.value,
                retry_count=retry_count,
            )

        # Publish this node's terminal state before advancing (which may publish
        # the next nodes' "running" events).
        publish_node_status(
            run_id,
            node_id,
            status.value,
            retry_count=retry_count,
            output=output,
            error=error,
        )
        _advance_after_node(session, run_id, node_id)


def _load_node(
    session: Session, run_id: uuid.UUID, node_id: str
) -> NodeExecution | None:
    return session.execute(
        select(NodeExecution).where(
            NodeExecution.run_id == run_id,
            NodeExecution.node_id == node_id,
        )
    ).scalar_one_or_none()


def _advance_after_node(session: Session, run_id: uuid.UUID, node_id: str) -> None:
    """Called after a node reaches a terminal state. If the node's level is fully
    settled, dispatch the next runnable nodes (skipping blocked ones)."""
    run = session.get(WorkflowRun, run_id)
    if run is None or run.status in _TERMINAL:
        return

    graph = _graph_for_run(session, run)
    try:
        levels = topological_sort(graph)
    except DagValidationError:
        return

    level_index: int | None = None
    for i, level in enumerate(levels):
        if node_id in level:
            level_index = i
            break
    if level_index is None:
        return

    if not _all_terminal(session, run_id, levels[level_index]):
        return

    _dispatch_from(session, run_id, graph, levels, level_index + 1)
