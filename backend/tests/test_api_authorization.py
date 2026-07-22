import uuid
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user
from app.api.files import router as files_router
from app.api.templates import router as templates_router
from app.api.workflows import router as workflows_router
from app.db.session import get_db
from app.models.user import UserRole
from app.services import workflow_service


def _user(role: UserRole, *, user_id: uuid.UUID | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id or uuid.uuid4(),
        role=role,
        email=f"{role.value}@example.com",
    )


def _app_as(user: SimpleNamespace) -> FastAPI:
    app = FastAPI()
    app.include_router(workflows_router)
    app.include_router(files_router)
    app.include_router(templates_router)

    async def current_user_override():
        return user

    async def db_override():
        yield object()

    app.dependency_overrides[get_current_user] = current_user_override
    app.dependency_overrides[get_db] = db_override
    return app


def _request(app: FastAPI, method: str, path: str, **kwargs) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(send())


@pytest.mark.parametrize(
    ("method", "path", "json_body"),
    [
        ("post", "/workflows", {"name": "blocked", "graph_json": {}}),
        ("put", "/workflows/{id}", {"name": "blocked"}),
        ("delete", "/workflows/{id}", None),
        ("post", "/workflows/{id}/publish", None),
        ("post", "/workflows/{id}/run", None),
        (
            "post",
            "/workflows/{id}/save-as-template",
            {"name": "blocked"},
        ),
        ("post", "/templates/{id}/clone", {}),
        (
            "post",
            "/files/upload-url",
            {"filename": "blocked.txt", "content_type": "text/plain"},
        ),
    ],
)
def test_viewer_cannot_perform_write_actions(method, path, json_body):
    app = _app_as(_user(UserRole.viewer))
    path = path.format(id=uuid.uuid4())

    response = _request(app, method, path, json=json_body)

    assert response.status_code == 403


def test_user_cannot_read_another_users_private_workflow(monkeypatch):
    requesting_user = _user(UserRole.editor)
    workflow = SimpleNamespace(id=uuid.uuid4(), owner_id=uuid.uuid4())

    async def get_workflow(_db, _workflow_id):
        return workflow

    monkeypatch.setattr(workflow_service, "get_workflow", get_workflow)
    app = _app_as(requesting_user)

    response = _request(app, "GET", f"/workflows/{workflow.id}")

    assert response.status_code == 403


def test_user_cannot_read_run_from_another_users_private_workflow(monkeypatch):
    requesting_user = _user(UserRole.viewer)
    workflow = SimpleNamespace(id=uuid.uuid4(), owner_id=uuid.uuid4())

    async def get_workflow(_db, _workflow_id):
        return workflow

    monkeypatch.setattr(workflow_service, "get_workflow", get_workflow)
    app = _app_as(requesting_user)

    response = _request(
        app, "GET", f"/workflows/{workflow.id}/runs/{uuid.uuid4()}"
    )

    assert response.status_code == 403


def test_user_cannot_clone_another_users_private_template(monkeypatch):
    requesting_user = _user(UserRole.editor)
    template = SimpleNamespace(
        id=uuid.uuid4(),
        created_by=uuid.uuid4(),
        is_public=False,
    )

    async def get_template(_db, _template_id):
        return template

    monkeypatch.setattr(workflow_service, "get_template", get_template)
    app = _app_as(requesting_user)

    response = _request(app, "POST", f"/templates/{template.id}/clone", json={})

    assert response.status_code == 403
