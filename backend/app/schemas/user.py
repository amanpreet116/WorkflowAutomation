import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.user import UserRole


class UserBase(BaseModel):
    email: EmailStr
    role: UserRole = UserRole.viewer


class UserCreate(UserBase):
    """Payload for creating a user (plaintext password, hashed before storage)."""

    password: str = Field(min_length=8, max_length=128)


class UserRead(UserBase):
    """Public representation of a user — never exposes the hashed password."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class UserInDB(UserRead):
    """Internal representation including the stored password hash."""

    hashed_password: str
