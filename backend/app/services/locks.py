"""Redis-backed distributed locks (async, used by the FastAPI layer).

Currently used to serialize the *dispatch* of a workflow run so a double-clicked
"Run" (or a scheduled trigger racing a manual one) can't create two runs at the
same instant. The lock intentionally covers only the create-run + enqueue moment
— NOT the run's full lifetime — so legitimate re-runs of the same workflow while
a previous run is still executing are never blocked.

Safety:
  * Acquire with ``SET key token NX PX <ttl>`` — atomic, and self-expiring so a
    crashed holder can't wedge the workflow forever.
  * Release with a compare-and-delete Lua script so we only delete the lock if we
    still own it (never delete a lock a later caller acquired after our TTL).
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager, contextmanager
from typing import Any, AsyncIterator, Iterator

import redis
import redis.asyncio as aioredis

from app.core.config import settings

# Only delete the key if its value still matches our token.
_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""

# A few seconds — comfortably longer than a create-run + Celery enqueue, short
# enough that a crash frees the workflow almost immediately.
DEFAULT_DISPATCH_TTL_SECONDS = 5.0


def _dispatch_key(workflow_id: Any) -> str:
    """The one lock key both the async (API) and sync (scheduler) paths contend
    on, so a manual trigger and a scheduled trigger of the same workflow can never
    both win."""
    return f"lock:workflow:{workflow_id}"


def _client() -> aioredis.Redis:
    return aioredis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )


def _client_sync() -> redis.Redis:
    return redis.Redis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )


@asynccontextmanager
async def redis_lock(
    key: str,
    ttl_seconds: float = DEFAULT_DISPATCH_TTL_SECONDS,
) -> AsyncIterator[bool]:
    """Acquire ``key`` with NX + TTL. Yields True if acquired, False otherwise.

    Releases the lock on exit only if we still hold it (token match).
    """
    token = str(uuid.uuid4())
    client = _client()
    acquired = bool(
        await client.set(key, token, nx=True, px=int(ttl_seconds * 1000))
    )
    try:
        yield acquired
    finally:
        if acquired:
            try:
                await client.eval(_RELEASE_LUA, 1, key, token)
            except Exception:  # noqa: BLE001 - lock will expire via TTL anyway
                pass
        await client.aclose()


def workflow_dispatch_lock(
    workflow_id: Any,
    ttl_seconds: float = DEFAULT_DISPATCH_TTL_SECONDS,
) -> Any:
    """Async lock guarding the dispatch of a single workflow's run (API layer)."""
    return redis_lock(_dispatch_key(workflow_id), ttl_seconds)


@contextmanager
def redis_lock_sync(
    key: str,
    ttl_seconds: float = DEFAULT_DISPATCH_TTL_SECONDS,
) -> Iterator[bool]:
    """Synchronous twin of :func:`redis_lock` for the Celery/scheduler layer.

    Uses the same key, NX+TTL acquire and compare-and-delete release, so it
    contends with the async lock on the identical Redis key.
    """
    token = str(uuid.uuid4())
    client = _client_sync()
    acquired = bool(client.set(key, token, nx=True, px=int(ttl_seconds * 1000)))
    try:
        yield acquired
    finally:
        if acquired:
            try:
                client.eval(_RELEASE_LUA, 1, key, token)
            except Exception:  # noqa: BLE001 - lock will expire via TTL anyway
                pass
        client.close()


def workflow_dispatch_lock_sync(
    workflow_id: Any,
    ttl_seconds: float = DEFAULT_DISPATCH_TTL_SECONDS,
) -> Any:
    """Sync lock guarding dispatch of a single workflow's run (scheduler layer)."""
    return redis_lock_sync(_dispatch_key(workflow_id), ttl_seconds)
