import uuid

from celery.result import AsyncResult
from fastapi import APIRouter

from app.services import storage
from app.workers.celery_app import celery_app
from app.workers.tasks import add_numbers

# Throwaway router to prove the Celery round-trip. Remove once real task
# enqueuing exists.
router = APIRouter(prefix="/test", tags=["test"])


@router.post("/enqueue")
def enqueue_add() -> dict[str, str]:
    result = add_numbers.delay(3, 4)
    return {"task_id": result.id}


@router.get("/result/{task_id}")
def get_result(task_id: str) -> dict[str, object]:
    result = AsyncResult(task_id, app=celery_app)
    return {
        "task_id": task_id,
        "status": result.status,
        "ready": result.ready(),
        "result": result.result if result.ready() else None,
    }


@router.post("/storage")
def test_storage() -> dict[str, object]:
    """Prove the storage layer works both ways: upload a small blob directly,
    read it back via download_bytes(), and hand out a presigned download URL."""
    file_key = f"test/{uuid.uuid4()}.txt"
    content = b"hello from the storage layer"

    storage.upload_bytes(file_key, content, content_type="text/plain")
    fetched = storage.download_bytes(file_key)

    return {
        "file_key": file_key,
        "roundtrip_ok": fetched == content,
        "content": fetched.decode("utf-8"),
        "download_url": storage.generate_presigned_download_url(file_key),
        "upload_url": storage.generate_presigned_upload_url(file_key),
    }
