"""WebSocket endpoint that streams a workflow run's live events to clients.

Clients connect to ``/ws/runs/{run_id}?token=<JWT>``. After authenticating and
authorizing (must own the workflow or be admin), the connection subscribes to the
Redis channel ``run:{run_id}`` (populated by ``app.services.events``) and forwards
every message to the client as JSON.

Each connection owns its own Redis pub/sub subscription, so multiple clients can
watch the same run simultaneously (Redis fans messages out to all subscribers).
Subscriptions are always torn down on disconnect.
"""

from __future__ import annotations

import asyncio
import uuid

import jwt
import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import settings
from app.core.logging import bound_contextvars, get_logger
from app.core.security import decode_token
from app.db.session import AsyncSessionLocal
from app.models.user import User, UserRole
from app.services import run_service, user_service, workflow_service
from app.services.events import run_channel

logger = get_logger(__name__)

router = APIRouter(tags=["ws"])

# WebSocket close codes (4000-4999 are application-defined).
_WS_UNAUTHENTICATED = 4401
_WS_FORBIDDEN = 4403


async def _authenticate_and_authorize(
    token: str | None, run_id: uuid.UUID
) -> tuple[User | None, int | None]:
    """Return (user, None) if allowed, else (None, close_code)."""
    if not token:
        return None, _WS_UNAUTHENTICATED
    try:
        payload = decode_token(token)
    except jwt.PyJWTError:
        return None, _WS_UNAUTHENTICATED
    if payload.get("type") != "access":
        return None, _WS_UNAUTHENTICATED
    subject = payload.get("sub")
    try:
        user_id = uuid.UUID(subject)
    except (ValueError, TypeError):
        return None, _WS_UNAUTHENTICATED

    async with AsyncSessionLocal() as db:
        user = await user_service.get_user_by_id(db, user_id)
        if user is None:
            return None, _WS_UNAUTHENTICATED

        run = await run_service.get_run(db, run_id)
        if run is None:
            return None, _WS_FORBIDDEN
        workflow = await workflow_service.get_workflow(db, run.workflow_id)
        if workflow is None:
            return None, _WS_FORBIDDEN
        if user.role != UserRole.admin and workflow.owner_id != user.id:
            return None, _WS_FORBIDDEN

    return user, None


async def _forward_events(websocket: WebSocket, pubsub: aioredis.client.PubSub) -> None:
    """Relay every Redis channel message to the WebSocket client."""
    async for message in pubsub.listen():
        if message.get("type") == "message":
            await websocket.send_text(message["data"])


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    """Block until the client disconnects (ignoring any inbound messages)."""
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        return


@router.websocket("/ws/runs/{run_id}")
async def run_events_ws(websocket: WebSocket, run_id: uuid.UUID) -> None:
    if settings.inline_execution:
        # The serverless UI reads durable status from Postgres. Keeping a
        # function alive for Redis pub/sub would waste the Hobby allowance.
        await websocket.close(code=4404)
        return
    with bound_contextvars(run_id=str(run_id)):
        token = websocket.query_params.get("token")
        user, close_code = await _authenticate_and_authorize(token, run_id)
        if user is None:
            # Reject during the handshake (before accept) with an app-specific code.
            logger.info("ws.rejected", close_code=close_code or _WS_UNAUTHENTICATED)
            await websocket.close(code=close_code or _WS_UNAUTHENTICATED)
            return
        await _run_ws_session(websocket, run_id, user)


async def _run_ws_session(websocket: WebSocket, run_id: uuid.UUID, user: User) -> None:
    await websocket.accept()
    logger.info("ws.connected", user_id=str(user.id))

    channel = run_channel(run_id)
    redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(channel)

    forward_task = asyncio.create_task(_forward_events(websocket, pubsub))
    disconnect_task = asyncio.create_task(_wait_for_disconnect(websocket))
    try:
        # Whichever finishes first (client disconnect, or the forwarder erroring)
        # ends the session.
        _, pending = await asyncio.wait(
            {forward_task, disconnect_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
    finally:
        # Always tear down the Redis subscription — no leaked connections.
        try:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
        finally:
            await redis_client.aclose()
        try:
            await websocket.close()
        except RuntimeError:
            # Already closed by the client.
            pass
        logger.info("ws.disconnected")
