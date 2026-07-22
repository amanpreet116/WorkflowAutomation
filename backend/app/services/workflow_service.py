from __future__ import annotations

import copy
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import (
    Workflow,
    WorkflowStatus,
    WorkflowTemplate,
    WorkflowVersion,
)
from app.schemas.workflow import (
    WorkflowCreate,
    WorkflowTemplateClone,
    WorkflowTemplateCreate,
    WorkflowUpdate,
)
from app.services.audit_service import add_audit_log


def _sanitize_template_graph(graph_json: dict[str, object]) -> dict[str, object]:
    sanitized = copy.deepcopy(graph_json)
    nodes = sanitized.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            data = node.get("data")
            if not isinstance(data, dict):
                continue
            if data.get("kind") != "file_upload":
                continue
            config = data.get("config")
            if isinstance(config, dict) and "file_key" in config:
                config.pop("file_key", None)
            if "file_key" in data:
                data.pop("file_key", None)
    return sanitized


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
    await db.flush()
    add_audit_log(
        db,
        user_id=owner_id,
        action="create",
        resource_type="workflow",
        resource_id=workflow.id,
    )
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


async def create_workflow_template(
    db: AsyncSession,
    *,
    created_by: uuid.UUID,
    graph_json: dict[str, object],
    data: WorkflowTemplateCreate,
) -> WorkflowTemplate:
    template = WorkflowTemplate(
        created_by=created_by,
        name=data.name,
        description=data.description,
        category=data.category,
        is_public=data.is_public,
        graph_json=_sanitize_template_graph(graph_json),
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)
    return template


async def list_templates(
    db: AsyncSession,
    *,
    current_user_id: uuid.UUID,
    is_admin: bool = False,
) -> list[WorkflowTemplate]:
    stmt = select(WorkflowTemplate).order_by(WorkflowTemplate.created_at.desc())
    if not is_admin:
        stmt = stmt.where(
            or_(
                WorkflowTemplate.is_public.is_(True),
                WorkflowTemplate.created_by == current_user_id,
            )
        )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_template(
    db: AsyncSession,
    template_id: uuid.UUID,
) -> WorkflowTemplate | None:
    return await db.get(WorkflowTemplate, template_id)


async def clone_template(
    db: AsyncSession,
    template: WorkflowTemplate,
    owner_id: uuid.UUID,
    payload: WorkflowTemplateClone,
) -> Workflow:
    workflow = Workflow(
        owner_id=owner_id,
        name=payload.name or template.name,
        description=payload.description if payload.description is not None else template.description,
        graph_json=template.graph_json,
        status=WorkflowStatus.draft,
    )
    db.add(workflow)
    await db.flush()
    add_audit_log(
        db,
        user_id=owner_id,
        action="create",
        resource_type="workflow",
        resource_id=workflow.id,
    )
    await db.commit()
    await db.refresh(workflow)
    return workflow


async def update_workflow(
    db: AsyncSession,
    workflow: Workflow,
    data: WorkflowUpdate,
    *,
    actor_id: uuid.UUID,
) -> Workflow:
    # Only apply fields the client actually provided.
    updates = data.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(workflow, field, value)
    add_audit_log(
        db,
        user_id=actor_id,
        action="edit",
        resource_type="workflow",
        resource_id=workflow.id,
    )
    await db.commit()
    await db.refresh(workflow)
    return workflow


async def set_status(
    db: AsyncSession,
    workflow: Workflow,
    status: WorkflowStatus,
    published_by: uuid.UUID | None = None,
    *,
    actor_id: uuid.UUID | None = None,
    audit_action: str | None = None,
) -> Workflow:
    workflow.status = status
    if audit_action:
        add_audit_log(
            db,
            user_id=actor_id,
            action=audit_action,
            resource_type="workflow",
            resource_id=workflow.id,
        )
    await db.commit()
    await db.refresh(workflow)
    return workflow


async def list_workflow_versions(
    db: AsyncSession, workflow_id: uuid.UUID
) -> list[WorkflowVersion]:
    stmt = select(WorkflowVersion).where(
        WorkflowVersion.workflow_id == workflow_id
    ).order_by(WorkflowVersion.version_number.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_workflow_version(
    db: AsyncSession, workflow_id: uuid.UUID, version_number: int
) -> WorkflowVersion | None:
    stmt = select(WorkflowVersion).where(
        WorkflowVersion.workflow_id == workflow_id,
        WorkflowVersion.version_number == version_number,
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_workflow_version(
    db: AsyncSession,
    workflow: Workflow,
    published_by: uuid.UUID | None,
) -> WorkflowVersion:
    stmt = select(func.coalesce(func.max(WorkflowVersion.version_number), 0))
    stmt = stmt.where(WorkflowVersion.workflow_id == workflow.id)
    result = await db.execute(stmt)
    current_max = result.scalar_one() or 0
    version_number = current_max + 1
    version = WorkflowVersion(
        workflow_id=workflow.id,
        version_number=version_number,
        graph_json=workflow.graph_json,
        published_by=published_by,
    )
    db.add(version)
    workflow.version = version_number
    await db.commit()
    await db.refresh(version)
    return version


async def rollback_workflow_version(
    db: AsyncSession,
    workflow: Workflow,
    version: WorkflowVersion,
    *,
    actor_id: uuid.UUID,
) -> Workflow:
    workflow.graph_json = version.graph_json
    add_audit_log(
        db,
        user_id=actor_id,
        action="edit",
        resource_type="workflow",
        resource_id=workflow.id,
    )
    await db.commit()
    await db.refresh(workflow)
    return workflow
