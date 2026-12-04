from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, StringConstraints


class RegisterRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    email: EmailStr
    display_name: Annotated[str, StringConstraints(min_length=2, max_length=160, strip_whitespace=True)]
    password: SecretStr = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)
    portal: Literal["student", "staff"] | None = None
    remember_me: bool = False


class UserView(BaseModel):
    id: str
    email: EmailStr
    display_name: str
    roles: list[str]
    role: str | None
    redirect_path: str


class SelectContextRequest(BaseModel):
    membership_id: UUID
    establishment_id: UUID | None = None


class AuthSessionResponse(BaseModel):
    user: UserView
    csrf_token: str


class PasswordChangeRequest(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=12, max_length=128)


class AccountDeactivationRequest(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=128)
