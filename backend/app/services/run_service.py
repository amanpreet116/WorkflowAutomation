import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow_run import NodeExecution, RunStatus, WorkflowRun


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
