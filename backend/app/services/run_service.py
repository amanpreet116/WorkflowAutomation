import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.sync_session import SyncSessionLocal
from app.models.workflow import Workflow, WorkflowStatus, WorkflowVersion
from app.models.workflow_run import NodeExecution, RunStatus, WorkflowRun
from app.services.dag import validate_dag
from app.services.audit_service import add_audit_log
from app.services.locks import workflow_dispatch_lock_sync


class RunNotFound(Exception):
    """The workflow to trigger does not exist."""


class RunValidationError(Exception):
    """The workflow's graph is structurally invalid; carries the messages."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("Workflow graph is invalid.")
        self.errors = errors


class RunConflict(Exception):
    """Another dispatch of the same workflow is already in progress."""


@contextmanager
def _dispatch_lock(session, workflow_id: uuid.UUID) -> Iterator[bool]:
    """Use Postgres itself as the cross-instance lock on serverless runtimes.

    The transaction-scoped advisory lock is released by the existing commit
    immediately before task execution. Docker keeps the Redis lock shared with
    Celery Beat.
    """
    if settings.inline_execution:
        acquired = bool(
            session.execute(
                text(
                    "SELECT pg_try_advisory_xact_lock("
                    "hashtextextended(:workflow_id, 0))"
                ),
                {"workflow_id": str(workflow_id)},
            ).scalar()
        )
        yield acquired
        return

    with workflow_dispatch_lock_sync(workflow_id) as acquired:
        yield acquired


def trigger_run_sync(
    workflow_id: uuid.UUID,
    triggered_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """Shared, synchronous trigger path used by BOTH the manual API endpoint and
    the scheduler.

    Steps (identical for manual and scheduled triggers):
      1. load the workflow (RunNotFound if missing)
      2. validate the DAG (RunValidationError if invalid)
      3. acquire the workflow dispatch lock (RunConflict if already held) — this is
         what makes a scheduled trigger and a manual trigger mutually exclusive
      4. create the WorkflowRun (pending) and enqueue orchestration
      5. release the lock (only the dispatch moment is guarded)

    ``triggered_by`` defaults to the workflow owner (used for scheduled runs, which
    have no requesting user). Returns the new run's id.
    """
    # Imported here to avoid importing Celery machinery at module import time.
    from app.workers.tasks import start_workflow_run

    with SyncSessionLocal() as session:
        workflow = session.get(Workflow, workflow_id)
        if workflow is None:
            raise RunNotFound(str(workflow_id))

        errors = validate_dag(workflow.graph_json or {})
        if errors:
            raise RunValidationError(errors)

        owner_id = workflow.owner_id
        wf_id = workflow.id
        workflow_version_id = None
        if workflow.status == WorkflowStatus.published:
            version_row = session.execute(
                select(WorkflowVersion)
                .where(WorkflowVersion.workflow_id == wf_id)
                .order_by(WorkflowVersion.version_number.desc())
            ).scalar_one_or_none()
            workflow_version_id = version_row.id if version_row else None

        with _dispatch_lock(session, wf_id) as acquired:
            if not acquired:
                raise RunConflict()

            run = WorkflowRun(
                workflow_id=wf_id,
                workflow_version_id=workflow_version_id,
                triggered_by=triggered_by or owner_id,
                status=RunStatus.pending,
            )
            session.add(run)
            session.flush()
            add_audit_log(
                session,
                user_id=triggered_by or owner_id,
                action="run-trigger",
                resource_type="workflow",
                resource_id=wf_id,
            )
            session.commit()
            run_id = run.id

            start_workflow_run.delay(str(run_id))
            return run_id


async def create_run(
    db: AsyncSession,
    *,
    workflow_id: uuid.UUID,
    triggered_by: uuid.UUID,
) -> WorkflowRun:
    run = WorkflowRun(
        workflow_id=workflow_id,
        triggered_by=triggered_by,
        status=RunStatus.pending,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


async def get_run(db: AsyncSession, run_id: uuid.UUID) -> WorkflowRun | None:
    return await db.get(WorkflowRun, run_id)


async def get_node_executions(
    db: AsyncSession,
    run_id: uuid.UUID,
) -> list[NodeExecution]:
    stmt = (
        select(NodeExecution)
        .where(NodeExecution.run_id == run_id)
        .order_by(NodeExecution.started_at, NodeExecution.node_id)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())
