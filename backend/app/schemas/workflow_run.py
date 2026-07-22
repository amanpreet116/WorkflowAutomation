import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.workflow_run import RunStatus


class WorkflowRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID | None
    status: RunStatus
    triggered_by: uuid.UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    error_message: str | None
    created_at: datetime


class NodeExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    node_id: str
    status: RunStatus
    input_data: dict[str, Any]
    output_data: dict[str, Any] | None
    error: str | None
    retry_count: int
    started_at: datetime | None
    finished_at: datetime | None


class WorkflowRunDetail(WorkflowRunRead):
    """A run plus all of its node execution rows (for polling progress)."""

    node_executions: list[NodeExecutionRead]
