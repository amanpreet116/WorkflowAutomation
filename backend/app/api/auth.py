import uuid

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_role
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.token import AccessToken, LoginRequest, RefreshRequest, Token
from app.schemas.user import UserCreate, UserRead
from app.services import user_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(payload: UserCreate, db: AsyncSession = Depends(get_db)) -> User:
    existing = await user_service.get_user_by_email(db, payload.email)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
        )
    # New sign-ups default to the "editor" role.
    user = await user_service.create_user(
        db,
        email=payload.email,
        password=payload.password,
        role=UserRole.editor,
    )
    return user


@router.post("/login", response_model=Token)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)) -> Token:
    user = await user_service.authenticate_user(db, payload.email, payload.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )
    subject = str(user.id)
    return Token(
        access_token=create_access_token(subject),
        refresh_token=create_refresh_token(subject),
    )


@router.post("/refresh", response_model=AccessToken)
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)) -> AccessToken:
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token.",
    )
    try:
        claims = decode_token(payload.refresh_token)
    except jwt.PyJWTError:
        raise invalid

    if claims.get("type") != "refresh":
        raise invalid

    subject = claims.get("sub")
    if subject is None:
        raise invalid

    # Ensure the user still exists before minting a new access token.
    try:
        user = await user_service.get_user_by_id(db, uuid.UUID(subject))
    except (ValueError, TypeError):
        raise invalid
    if user is None:
        raise invalid

    return AccessToken(access_token=create_access_token(subject))


@router.get("/me", response_model=UserRead)
async def me(
    current_user: User = Depends(
        require_role(UserRole.admin, UserRole.editor, UserRole.viewer)
    ),
) -> User:
    return current_user


@router.get("/admin-only")
async def admin_only(
    current_user: User = Depends(require_role(UserRole.admin)),
) -> dict[str, str]:
    """Throwaway endpoint to prove RBAC: only admins get 200, others get 403."""
    return {"message": f"Hello admin {current_user.email}"}
