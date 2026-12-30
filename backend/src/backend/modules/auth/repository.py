"""Raw SQL repository operations for administrator accounts and sessions."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

import psycopg

from backend.core.exceptions import DuplicateAdminUsernameError
from backend.db.connection import get_db_connection


@dataclass(frozen=True)
class AdminRecord:
    """Database row from app_auth.admins."""

    id: UUID
    username: str
    password_hash: str = field(repr=False)
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class AdminSessionRecord:
    """Database row from app_auth.admin_sessions."""

    id: UUID
    admin_id: UUID
    token_hash: str = field(repr=False)
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class AdminSessionWithAdminRecord:
    """Joined session and administrator record for session validation."""

    session_id: UUID
    admin_id: UUID
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    admin_username: str
    admin_is_active: bool


def get_admin_by_username(username: str) -> AdminRecord | None:
    """Retrieve an administrator by username using case-insensitive matching."""
    query = """
        SELECT id, username, password_hash, is_active, created_at, updated_at
        FROM app_auth.admins
        WHERE lower(username) = lower(%s)
        LIMIT 1
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (username,))
            row = cursor.fetchone()

    if row is None:
        return None

    return AdminRecord(
        id=row[0],
        username=row[1],
        password_hash=row[2],
        is_active=row[3],
        created_at=row[4],
        updated_at=row[5],
    )


def create_admin(*, username: str, password_hash: str) -> AdminRecord:
    """Insert a new active administrator into app_auth.admins."""
    query = """
        INSERT INTO app_auth.admins (username, password_hash, is_active)
        VALUES (%s, %s, TRUE)
        RETURNING id, username, password_hash, is_active, created_at, updated_at
    """
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, (username, password_hash))
                row = cursor.fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise DuplicateAdminUsernameError() from exc

    if row is None:
        raise RuntimeError("Failed to retrieve created administrator record.")

    return AdminRecord(
        id=row[0],
        username=row[1],
        password_hash=row[2],
        is_active=row[3],
        created_at=row[4],
        updated_at=row[5],
    )


def create_admin_session(
    *,
    admin_id: UUID,
    token_hash: str,
    created_at: datetime,
    expires_at: datetime,
) -> AdminSessionRecord:
    """Insert and commit a new administrator session in app_auth.admin_sessions."""
    query = """
        INSERT INTO app_auth.admin_sessions (admin_id, token_hash, created_at, expires_at)
        VALUES (%s, %s, %s, %s)
        RETURNING id, admin_id, token_hash, created_at, expires_at, revoked_at
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (admin_id, token_hash, created_at, expires_at))
            row = cursor.fetchone()

    if row is None:
        raise RuntimeError("Failed to retrieve created administrator session record.")

    return AdminSessionRecord(
        id=row[0],
        admin_id=row[1],
        token_hash=row[2],
        created_at=row[3],
        expires_at=row[4],
        revoked_at=row[5],
    )


def get_admin_session_by_token_hash(
    token_hash: str,
) -> AdminSessionWithAdminRecord | None:
    """Retrieve a session and its associated administrator account by token hash."""
    query = """
        SELECT
            s.id,
            s.admin_id,
            s.created_at,
            s.expires_at,
            s.revoked_at,
            a.username,
            a.is_active
        FROM app_auth.admin_sessions AS s
        INNER JOIN app_auth.admins AS a
            ON a.id = s.admin_id
        WHERE s.token_hash = %s
        LIMIT 1
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (token_hash,))
            row = cursor.fetchone()

    if row is None:
        return None

    return AdminSessionWithAdminRecord(
        session_id=row[0],
        admin_id=row[1],
        created_at=row[2],
        expires_at=row[3],
        revoked_at=row[4],
        admin_username=row[5],
        admin_is_active=row[6],
    )


def revoke_admin_session_by_token_hash(token_hash: str) -> bool:
    """Revoke an active session in app_auth.admin_sessions by setting revoked_at.

    Returns True if an unrevoked session was updated, or False if no active
    session matched (keeping repeated logout calls idempotent).
    """
    # GREATEST(NOW(), created_at) uses NOW() while preventing check-constraint
    # failures if slight clock skew exists between the app server and PostgreSQL.
    query = """
        UPDATE app_auth.admin_sessions
        SET revoked_at = GREATEST(NOW(), created_at)
        WHERE token_hash = %s
          AND revoked_at IS NULL
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (token_hash,))
            return cursor.rowcount > 0
