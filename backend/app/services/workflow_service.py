import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import Workflow, WorkflowStatus
from app.schemas.workflow import WorkflowCreate, WorkflowUpdate


async def create_workflow(
    db: AsyncSession,
    *,
    owner_id: uuid.UUID,
    data: WorkflowCreate,
) -> Workflow:
    workflow = Workflow(
        owner_id=owner_id,
        name=data.name,
        description=data.description,
        graph_json=data.graph_json,
        status=WorkflowStatus.draft,
    )
    db.add(workflow)
    await db.commit()
    await db.refresh(workflow)
    return workflow


async def get_workflow(db: AsyncSession, workflow_id: uuid.UUID) -> Workflow | None:
    return await db.get(Workflow, workflow_id)


async def list_workflows(
    db: AsyncSession,
    *,
    owner_id: uuid.UUID | None = None,
) -> list[Workflow]:
    """List workflows. If ``owner_id`` is None, return all (admin view)."""
    stmt = select(Workflow).order_by(Workflow.created_at.desc())
    if owner_id is not None:
        stmt = stmt.where(Workflow.owner_id == owner_id)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def update_workflow(
    db: AsyncSession,
    workflow: Workflow,
    data: WorkflowUpdate,
) -> Workflow:
    # Only apply fields the client actually provided.
    updates = data.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(workflow, field, value)
    await db.commit()
    await db.refresh(workflow)
    return workflow


async def set_status(
    db: AsyncSession,
    workflow: Workflow,
    status: WorkflowStatus,
) -> Workflow:
    workflow.status = status
    await db.commit()
    await db.refresh(workflow)
    return workflow
