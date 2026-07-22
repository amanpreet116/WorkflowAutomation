import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import router as auth_router
from app.api.files import router as files_router
from app.api.templates import router as templates_router
from app.api.workflows import router as workflows_router
from app.api.ws import router as ws_router
from app.core.config import settings
from app.db.session import get_db
from app.services.storage import init_storage

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Ensure the object-storage bucket exists. Don't hard-fail startup if MinIO
    # is briefly unavailable — the rest of the API should still come up.
    try:
        init_storage()
    except Exception:  # noqa: BLE001
        logger.warning("Object storage init failed on startup", exc_info=True)
    yield


app = FastAPI(
    title="AI Workflow Automation Platform",
    description="Backend API for a scoped workflow automation platform.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(workflows_router)
app.include_router(files_router)
app.include_router(templates_router)
app.include_router(ws_router)


@app.get("/")
def read_root() -> dict[str, str]:
    return {"message": "Backend skeleton is up and running."}


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}
