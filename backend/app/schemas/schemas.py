"""Pydantic request/response models (input validation)."""
import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshIn(BaseModel):
    refresh_token: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: str
    is_active: bool
    model_config = {"from_attributes": True}


class UserCreate(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=200)
    role: str = Field(pattern="^(admin|manager|employee)$")


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = Field(default=None, pattern="^(admin|manager|employee)$")
    is_active: bool | None = None


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class ClientOut(BaseModel):
    id: uuid.UUID
    name: str
    is_demo: bool
    created_at: datetime
    model_config = {"from_attributes": True}


class AssignIn(BaseModel):
    user_id: uuid.UUID
