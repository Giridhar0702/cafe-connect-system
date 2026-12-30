"""Business logic for administrator login and server-side session validation."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from backend.core import config
from backend.core.exceptions import (
    InvalidCredentialsError,
    UnauthenticatedAdminError,
)
from backend.core.security import (
    generate_session_token,
    hash_session_token,
    verify_dummy_password,
    verify_password,
)
from backend.modules.auth import repository
from backend.modules.auth.schemas import AdminPublic

MAX_RAW_SESSION_TOKEN_LENGTH = 512


@dataclass(frozen=True)
class AdminLoginResult:
    """Internal result returned to the HTTP router after successful login."""

    admin: AdminPublic
    raw_token: str = field(repr=False)
    created_at: datetime
    expires_at: datetime


def authenticate_admin(
    *,
    username: str,
    password: str,
    session_lifetime_hours: int | None = None,
) -> AdminLoginResult:
    """Authenticate an administrator and persist a hashed server-side session."""
    normalized_username = username.strip()
    admin = repository.get_admin_by_username(normalized_username)

    if admin is None:
        # Equalize timing against Argon2id verification on existing accounts.
        verify_dummy_password(password)
        raise InvalidCredentialsError()

    password_valid = verify_password(password, admin.password_hash)
    if not password_valid or not admin.is_active:
        raise InvalidCredentialsError()

    raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token)

    lifetime_hours = (
        session_lifetime_hours
        if session_lifetime_hours is not None
        else config.auth_config.session_lifetime_hours
    )
    created_at = datetime.now(timezone.utc)
    expires_at = created_at + timedelta(hours=lifetime_hours)

    session = repository.create_admin_session(
        admin_id=admin.id,
        token_hash=token_hash,
        created_at=created_at,
        expires_at=expires_at,
    )

    return AdminLoginResult(
        admin=AdminPublic(id=admin.id, username=admin.username),
        raw_token=raw_token,
        created_at=session.created_at,
        expires_at=session.expires_at,
    )


def validate_admin_session(raw_token: str | None) -> AdminPublic:
    """Validate an admin session token and return safe administrator identity."""
    if (
        not raw_token
        or not isinstance(raw_token, str)
        or len(raw_token) > MAX_RAW_SESSION_TOKEN_LENGTH
    ):
        raise UnauthenticatedAdminError()

    token_hash = hash_session_token(raw_token)
    session_record = repository.get_admin_session_by_token_hash(token_hash)

    if session_record is None:
        raise UnauthenticatedAdminError()

    if session_record.revoked_at is not None:
        raise UnauthenticatedAdminError()

    now_utc = datetime.now(timezone.utc)
    if session_record.expires_at <= now_utc:
        raise UnauthenticatedAdminError()

    if not session_record.admin_is_active:
        raise UnauthenticatedAdminError()

    return AdminPublic(
        id=session_record.admin_id,
        username=session_record.admin_username,
    )


def logout_admin_session(raw_token: str | None) -> bool:
    """Idempotently revoke an administrator session by its raw cookie token.

    Returns True if an unrevoked session was revoked in PostgreSQL, or False
    if no token was supplied or the session was already revoked/unknown.
    """
    if (
        not raw_token
        or not isinstance(raw_token, str)
        or len(raw_token) > MAX_RAW_SESSION_TOKEN_LENGTH
    ):
        return False

    token_hash = hash_session_token(raw_token)
    return repository.revoke_admin_session_by_token_hash(token_hash)
