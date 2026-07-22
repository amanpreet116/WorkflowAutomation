import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.user import User, UserRole
from app.models.workflow import Workflow, WorkflowTemplate
from app.schemas.workflow import (
    WorkflowRead,
    WorkflowTemplateClone,
    WorkflowTemplateRead,
)
from app.services import workflow_service

router = APIRouter(prefix="/templates", tags=["templates"])


def _can_access(template: WorkflowTemplate, user: User) -> bool:
    return (
        user.role == UserRole.admin
        or template.is_public
        or template.created_by == user.id
    )


@router.get("", response_model=list[WorkflowTemplateRead])
async def list_templates(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[WorkflowTemplate]:
    return await workflow_service.list_templates(
        db,
        current_user_id=current_user.id,
        is_admin=current_user.role == UserRole.admin,
    )


@router.post("/{template_id}/clone", response_model=WorkflowRead, status_code=201)
async def clone_template(
    template_id: uuid.UUID,
    payload: WorkflowTemplateClone,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    template = await workflow_service.get_template(db, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if not _can_access(template, current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this template.",
        )
    return await workflow_service.clone_template(
        db, template, current_user.id, payload
    )
