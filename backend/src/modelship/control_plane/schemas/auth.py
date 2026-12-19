"""Pydantic schemas for Control Plane authentication, sessions, and users."""

from pydantic import BaseModel, ConfigDict, Field

from modelship.control_plane.security.permissions import Role


class LoginRequest(BaseModel):
    """Username and password credential payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    """Refresh-token exchange payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    refresh_token: str = Field(min_length=16, max_length=512)


class CreateUserRequest(BaseModel):
    """Privileged operator/approver user provisioning payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: str = Field(min_length=2, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(min_length=8, max_length=256)
    role: Role
    email: str | None = Field(default=None, max_length=256)


class UserPublicResponse(BaseModel):
    """Public user identity without password digests."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    username: str
    email: str | None = None
    role: Role
    is_active: bool
    created_at: str


class TokenResponse(BaseModel):
    """Short-lived access JWT + rotatable opaque refresh token response."""

    model_config = ConfigDict(extra="forbid")

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    user: UserPublicResponse


class LogoutResponse(BaseModel):
    """Session logout confirmation."""

    model_config = ConfigDict(extra="forbid")

    revoked: bool
    session_id: str
