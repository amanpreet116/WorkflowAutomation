"""File upload support: hand the frontend a presigned URL so it can upload
directly to MinIO, then store only the returned ``file_key`` in a node's config.

The actual bytes never pass through FastAPI — the browser PUTs straight to MinIO.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.api.deps import require_role
from app.core.config import settings
from app.models.user import User, UserRole
from app.services import storage

router = APIRouter(prefix="/files", tags=["files"])


class PresignUploadRequest(BaseModel):
    filename: str
    content_type: str | None = None


class PresignUploadResponse(BaseModel):
    file_key: str
    upload_url: str


def _safe_filename(name: str) -> str:
    """Keep only the base name; strip path separators so keys stay predictable."""
    base = name.replace("\\", "/").split("/")[-1].strip()
    return base or "file"


@router.post("/upload-url", response_model=PresignUploadResponse)
def create_upload_url(
    payload: PresignUploadRequest,
    current_user: User = Depends(require_role(UserRole.editor, UserRole.admin)),
) -> PresignUploadResponse:
    """Return a short-lived presigned PUT URL and the key to store in node config.

    The key is namespaced per user and per upload so uploads never collide.
    """
    if settings.inline_execution:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="File upload and OCR require the full Docker deployment.",
        )
    file_key = (
        f"uploads/{current_user.id}/{uuid.uuid4()}/"
        f"{_safe_filename(payload.filename)}"
    )
    upload_url = storage.generate_presigned_upload_url(file_key)
    return PresignUploadResponse(file_key=file_key, upload_url=upload_url)
