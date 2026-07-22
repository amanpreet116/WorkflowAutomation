import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.user import User, UserRole
from app.models.workflow import Workflow, WorkflowStatus
from app.models.workflow_run import WorkflowRun
from app.schemas.workflow import (
    WorkflowCreate,
    WorkflowRead,
    WorkflowTemplateCreate,
    WorkflowTemplateRead,
    WorkflowUpdate,
    WorkflowVersionRead,
)
from app.schemas.workflow_run import (
    NodeExecutionRead,
    WorkflowRunDetail,
    WorkflowRunRead,
)
from app.services import run_service, workflow_service
from app.services.dag import validate_dag
from app.services.run_service import RunConflict, RunValidationError

router = APIRouter(prefix="/workflows", tags=["workflows"])


async def _get_workflow_or_404(db: AsyncSession, workflow_id: uuid.UUID) -> Workflow:
    workflow = await workflow_service.get_workflow(db, workflow_id)
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workflow not found.",
        )
    return workflow


def _ensure_owner_or_admin(workflow: Workflow, user: User) -> None:
    if user.role != UserRole.admin and workflow.owner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this workflow.",
        )


@router.post("", response_model=WorkflowRead, status_code=status.HTTP_201_CREATED)
async def create_workflow(
    payload: WorkflowCreate,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    return await workflow_service.create_workflow(
        db, owner_id=current_user.id, data=payload
    )


@router.get("", response_model=list[WorkflowRead])
async def list_workflows(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[Workflow]:
    # Admins see everything; everyone else sees only their own workflows.
    owner_id = None if current_user.role == UserRole.admin else current_user.id
    return await workflow_service.list_workflows(db, owner_id=owner_id)


@router.get("/{workflow_id}", response_model=WorkflowRead)
async def get_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)
    return workflow


@router.put("/{workflow_id}", response_model=WorkflowRead)
async def update_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowUpdate,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)
    return await workflow_service.update_workflow(
        db, workflow, payload, actor_id=current_user.id
    )


@router.delete("/{workflow_id}", response_model=WorkflowRead)
async def delete_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    """Soft delete: mark the workflow as archived rather than removing the row."""
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)
    return await workflow_service.set_status(
        db,
        workflow,
        WorkflowStatus.archived,
        actor_id=current_user.id,
        audit_action="delete",
    )


@router.post("/{workflow_id}/publish", response_model=WorkflowRead)
async def publish_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)

    # Gate publishing on a structurally valid graph.
    errors = validate_dag(workflow.graph_json or {})
    if errors:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "Workflow graph is invalid and cannot be published.",
                "errors": errors,
            },
        )

    await workflow_service.create_workflow_version(
        db, workflow, published_by=current_user.id
    )
    return await workflow_service.set_status(
        db,
        workflow,
        WorkflowStatus.published,
        actor_id=current_user.id,
        audit_action="publish",
    )


@router.post(
    "/{workflow_id}/save-as-template",
    response_model=WorkflowTemplateRead,
    status_code=status.HTTP_201_CREATED,
)
async def save_as_template(
    workflow_id: uuid.UUID,
    payload: WorkflowTemplateCreate,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
):
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)
    return await workflow_service.create_workflow_template(
        db,
        created_by=current_user.id,
        graph_json=workflow.graph_json,
        data=payload,
    )


@router.get(
    "/{workflow_id}/versions",
    response_model=list[WorkflowVersionRead],
)
async def list_workflow_versions(
    workflow_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[WorkflowVersionRead]:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)
    versions = await workflow_service.list_workflow_versions(db, workflow.id)
    return [WorkflowVersionRead.model_validate(v) for v in versions]


@router.post("/{workflow_id}/versions/{version_number}/rollback", response_model=WorkflowRead)
async def rollback_workflow_version(
    workflow_id: uuid.UUID,
    version_number: int,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> Workflow:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)
    version = await workflow_service.get_workflow_version(
        db, workflow.id, version_number
    )
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workflow version not found.",
        )
    return await workflow_service.rollback_workflow_version(
        db, workflow, version, actor_id=current_user.id
    )


@router.post(
    "/{workflow_id}/run",
    response_model=WorkflowRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
    db: AsyncSession = Depends(get_db),
) -> WorkflowRun:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)

    # Delegate to the shared trigger used by the scheduler too, so manual and
    # scheduled triggers run the exact same validate -> lock -> create -> enqueue
    # path (and contend on the same dispatch lock). Run it in a threadpool since
    # it's synchronous (sync DB session + sync Redis lock).
    try:
        run_id = await run_in_threadpool(
            run_service.trigger_run_sync, workflow.id, current_user.id
        )
    except RunValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "Workflow graph is invalid and cannot be run.",
                "errors": exc.errors,
            },
        ) from exc
    except RunConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A run for this workflow is already being dispatched. "
            "Please try again in a moment.",
        ) from exc

    run = await run_service.get_run(db, run_id)
    if run is None:  # extremely unlikely (just created), but keep types honest
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Run was created but could not be loaded.",
        )
    return run


@router.get("/{workflow_id}/runs/{run_id}", response_model=WorkflowRunDetail)
async def get_workflow_run(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WorkflowRunDetail:
    workflow = await _get_workflow_or_404(db, workflow_id)
    _ensure_owner_or_admin(workflow, current_user)

    run = await run_service.get_run(db, run_id)
    if run is None or run.workflow_id != workflow.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Run not found for this workflow.",
        )

    node_executions = await run_service.get_node_executions(db, run_id)
    return WorkflowRunDetail(
        **WorkflowRunRead.model_validate(run).model_dump(),
        node_executions=[
            NodeExecutionRead.model_validate(ne) for ne in node_executions
        ],
    )
