"""Pydantic request and response schemas for administrator authentication."""

from typing import Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    SecretStr,
    field_validator,
    model_validator,
)

MAX_USERNAME_LENGTH = 100
MAX_PASSWORD_LENGTH = 256


class AdminLoginRequest(BaseModel):
    """Administrator login payload with strict length limits and password redaction."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: str
    password: SecretStr

    @model_validator(mode="before")
    @classmethod
    def _protect_sensitive_inputs(cls, data: Any) -> Any:
        """Wrap or scrub password input before field validation so errors never echo it."""
        if not isinstance(data, dict):
            # Avoid echoing arbitrary raw payloads that might contain secrets.
            return None

        sanitized = dict(data)
        if "password" in sanitized:
            raw_password = sanitized["password"]
            if isinstance(raw_password, str):
                sanitized["password"] = SecretStr(raw_password)
            elif not isinstance(raw_password, SecretStr):
                sanitized["password"] = None
        return sanitized

    @field_validator("username", mode="before")
    @classmethod
    def _normalize_username(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("username", mode="after")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        if not value:
            raise ValueError("Username must not be empty.")
        if len(value) > MAX_USERNAME_LENGTH:
            raise ValueError(
                f"Username must be at most {MAX_USERNAME_LENGTH} characters."
            )
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("Username contains invalid control characters.")
        return value

    @field_validator("password", mode="after")
    @classmethod
    def _validate_password(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value()
        if not secret:
            raise ValueError("Password must not be empty.")
        if len(secret) > MAX_PASSWORD_LENGTH:
            raise ValueError(
                f"Password must be at most {MAX_PASSWORD_LENGTH} characters."
            )
        if "\x00" in secret:
            raise ValueError("Password contains invalid characters.")
        return value


class AdminPublic(BaseModel):
    """Safe administrator identity returned in API responses and dependencies."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    username: str


class AdminLoginResponse(BaseModel):
    """Response body returned upon successful administrator login."""

    model_config = ConfigDict(extra="forbid")

    message: str = "Login successful"
    admin: AdminPublic


class AdminMeResponse(BaseModel):
    """Response body returned for administrator session verification."""

    model_config = ConfigDict(extra="forbid")

    admin: AdminPublic
