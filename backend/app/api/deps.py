import uuid
from collections.abc import Awaitable, Callable

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import get_db
from app.models.user import User, UserRole
from app.services import user_service

bearer_scheme = HTTPBearer(auto_error=True)

_credentials_exception = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    token = credentials.credentials
    try:
        payload = decode_token(token)
    except jwt.PyJWTError:
        raise _credentials_exception

    if payload.get("type") != "access":
        raise _credentials_exception

    subject = payload.get("sub")
    if subject is None:
        raise _credentials_exception

    try:
        user_id = uuid.UUID(subject)
    except (ValueError, TypeError):
        raise _credentials_exception

    user = await user_service.get_user_by_id(db, user_id)
    if user is None:
        raise _credentials_exception
    return user


def require_role(
    *allowed_roles: UserRole,
) -> Callable[[User], Awaitable[User]]:
    """Dependency factory: allow only users whose role is in ``allowed_roles``.

    Builds on ``get_current_user`` (so authentication is enforced first) and
    raises 403 if the authenticated user's role isn't permitted.

    Usage:
        @router.get("/admin", dependencies=[Depends(require_role(UserRole.admin))])
        # or to access the user object:
        async def route(user: User = Depends(require_role(UserRole.admin))): ...
    """

    async def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this resource.",
            )
        return current_user

    return _checker
