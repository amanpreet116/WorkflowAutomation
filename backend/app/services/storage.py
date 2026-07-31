"""Object storage (MinIO / S3-compatible) access.

Two access patterns:

  * Presigned URLs — the frontend uploads/downloads files *directly* to MinIO
    (``generate_presigned_upload_url`` / ``generate_presigned_download_url``), so
    large files never proxy through FastAPI.
  * Direct bytes — workers read/write file contents server-side
    (``upload_bytes`` / ``download_bytes``).

The MinIO SDK is synchronous. FastAPI runs sync path operations in a threadpool,
and Celery tasks are sync, so blocking calls here are fine in both contexts.
"""

from __future__ import annotations

import io
from datetime import timedelta

from minio import Minio

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_client: Minio | None = None


def get_client() -> Minio:
    """Lazily build a shared MinIO client (thread-safe for these operations)."""
    global _client
    if _client is None:
        _client = Minio(
            settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_USE_SSL,
        )
    return _client


def init_storage() -> None:
    """Ensure the configured bucket exists. Safe to call repeatedly."""
    client = get_client()
    bucket = settings.MINIO_BUCKET
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
        logger.info("storage.bucket_created", bucket=bucket)
    else:
        logger.debug("storage.bucket_exists", bucket=bucket)


def _expiry() -> timedelta:
    return timedelta(seconds=settings.PRESIGNED_URL_EXPIRE_SECONDS)


def generate_presigned_upload_url(file_key: str) -> str:
    """Short-lived presigned PUT URL for direct browser -> MinIO upload."""
    return get_client().presigned_put_object(
        settings.MINIO_BUCKET, file_key, expires=_expiry()
    )


def generate_presigned_download_url(file_key: str) -> str:
    """Short-lived presigned GET URL for direct browser <- MinIO download."""
    return get_client().presigned_get_object(
        settings.MINIO_BUCKET, file_key, expires=_expiry()
    )


def upload_bytes(
    file_key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
) -> None:
    """Write raw bytes to ``file_key`` (server-side, e.g. from a worker)."""
    get_client().put_object(
        settings.MINIO_BUCKET,
        file_key,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type,
    )


def download_bytes(file_key: str) -> bytes:
    """Read the full object at ``file_key`` into memory (server-side)."""
    response = None
    try:
        response = get_client().get_object(settings.MINIO_BUCKET, file_key)
        return response.read()
    finally:
        if response is not None:
            response.close()
            response.release_conn()
