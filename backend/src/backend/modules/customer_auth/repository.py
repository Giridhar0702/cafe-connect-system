"""Raw SQL repository operations for customer accounts, OTP challenges, and sessions."""

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import struct
from uuid import UUID

import psycopg

from backend.db.connection import get_db_connection


@dataclass(frozen=True)
class CustomerRecord:
    """Database row from app_auth.customers."""

    id: UUID
    mobile_number: str
    full_name: str | None
    is_active: bool
    phone_verified_at: datetime
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class OtpChallengeRecord:
    """Database row from app_auth.customer_otp_challenges."""

    id: UUID
    mobile_number: str
    provider: str
    provider_otp_id: str = field(repr=False)
    delivery_channel: str | None
    delivery_status: str | None
    delivered_at: datetime | None
    attempt_count: int
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None
    invalidated_at: datetime | None


@dataclass(frozen=True)
class CustomerSessionRecord:
    """Database row from app_auth.customer_sessions."""

    id: UUID
    customer_id: UUID
    token_hash: str = field(repr=False)
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class CustomerSessionWithCustomerRecord:
    """Joined session and customer row for session validation."""

    session_id: UUID
    customer_id: UUID
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    customer_mobile_number: str
    customer_full_name: str | None
    customer_is_active: bool
    customer_phone_verified_at: datetime


def _derive_advisory_lock_key(mobile_number: str) -> int:
    """Derive a deterministic signed 64-bit PostgreSQL advisory lock key for a mobile number."""
    digest = hashlib.sha256(f"customer_otp:{mobile_number}".encode("utf-8")).digest()
    return struct.unpack(">q", digest[:8])[0]


def acquire_mobile_otp_lock(conn: psycopg.Connection, mobile_number: str) -> None:
    """Acquire a transaction-scoped advisory lock serializing OTP operations per mobile."""
    lock_key = _derive_advisory_lock_key(mobile_number)
    with conn.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))


def _row_to_customer(row: tuple) -> CustomerRecord:
    return CustomerRecord(
        id=row[0],
        mobile_number=row[1],
        full_name=row[2],
        is_active=row[3],
        phone_verified_at=row[4],
        created_at=row[5],
        updated_at=row[6],
    )


def _row_to_otp_challenge(row: tuple) -> OtpChallengeRecord:
    return OtpChallengeRecord(
        id=row[0],
        mobile_number=row[1],
        provider=row[2],
        provider_otp_id=row[3],
        delivery_channel=row[4],
        delivery_status=row[5],
        delivered_at=row[6],
        attempt_count=row[7],
        created_at=row[8],
        expires_at=row[9],
        consumed_at=row[10],
        invalidated_at=row[11],
    )


def _row_to_customer_session(row: tuple) -> CustomerSessionRecord:
    return CustomerSessionRecord(
        id=row[0],
        customer_id=row[1],
        token_hash=row[2],
        created_at=row[3],
        expires_at=row[4],
        revoked_at=row[5],
    )


def list_recent_otp_challenge_timestamps_on_conn(
    conn: psycopg.Connection,
    mobile_number: str,
    *,
    since: datetime,
) -> list[datetime]:
    """Return challenge creation timestamps for mobile_number created on or after since."""
    query = """
        SELECT created_at
        FROM app_auth.customer_otp_challenges
        WHERE mobile_number = %s
          AND created_at >= %s
        ORDER BY created_at DESC
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (mobile_number, since))
        return [row[0] for row in cursor.fetchall()]


def invalidate_pending_otp_challenges_on_conn(
    conn: psycopg.Connection,
    mobile_number: str,
) -> int:
    """Invalidate all unresolved OTP challenges for the given mobile number."""
    query = """
        UPDATE app_auth.customer_otp_challenges
        SET invalidated_at = GREATEST(NOW(), created_at)
        WHERE mobile_number = %s
          AND consumed_at IS NULL
          AND invalidated_at IS NULL
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (mobile_number,))
        return cursor.rowcount


def create_otp_challenge_on_conn(
    conn: psycopg.Connection,
    *,
    mobile_number: str,
    provider: str,
    provider_otp_id: str,
    created_at: datetime,
    expires_at: datetime,
) -> OtpChallengeRecord:
    """Insert a new OTP challenge row into app_auth.customer_otp_challenges."""
    query = """
        INSERT INTO app_auth.customer_otp_challenges (
            mobile_number,
            provider,
            provider_otp_id,
            attempt_count,
            created_at,
            expires_at
        )
        VALUES (%s, %s, %s, 0, %s, %s)
        RETURNING
            id,
            mobile_number,
            provider,
            provider_otp_id,
            delivery_channel,
            delivery_status,
            delivered_at,
            attempt_count,
            created_at,
            expires_at,
            consumed_at,
            invalidated_at
    """
    with conn.cursor() as cursor:
        cursor.execute(
            query,
            (mobile_number, provider, provider_otp_id, created_at, expires_at),
        )
        row = cursor.fetchone()

    if row is None:
        raise RuntimeError("Failed to retrieve created OTP challenge record.")
    return _row_to_otp_challenge(row)


def get_otp_challenge_by_id(challenge_id: UUID) -> OtpChallengeRecord | None:
    """Retrieve an OTP challenge by its internal UUID."""
    with get_db_connection() as conn:
        return get_otp_challenge_by_id_on_conn(conn, challenge_id, for_update=False)


def get_otp_challenge_by_id_on_conn(
    conn: psycopg.Connection,
    challenge_id: UUID,
    *,
    for_update: bool = False,
) -> OtpChallengeRecord | None:
    """Retrieve an OTP challenge by its internal UUID on an existing connection."""
    lock_clause = " FOR UPDATE" if for_update else ""
    query = f"""
        SELECT
            id,
            mobile_number,
            provider,
            provider_otp_id,
            delivery_channel,
            delivery_status,
            delivered_at,
            attempt_count,
            created_at,
            expires_at,
            consumed_at,
            invalidated_at
        FROM app_auth.customer_otp_challenges
        WHERE id = %s
        LIMIT 1{lock_clause}
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (challenge_id,))
        row = cursor.fetchone()

    if row is None:
        return None
    return _row_to_otp_challenge(row)


def update_otp_delivery_status(
    challenge_id: UUID,
    *,
    delivery_channel: str | None,
    delivery_status: str | None,
    delivered_at: datetime | None,
) -> OtpChallengeRecord | None:
    """Persist delivery status fields fetched from MiniMoth for an OTP challenge."""
    query = """
        UPDATE app_auth.customer_otp_challenges
        SET delivery_channel = %s,
            delivery_status = %s,
            delivered_at = %s
        WHERE id = %s
        RETURNING
            id,
            mobile_number,
            provider,
            provider_otp_id,
            delivery_channel,
            delivery_status,
            delivered_at,
            attempt_count,
            created_at,
            expires_at,
            consumed_at,
            invalidated_at
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                query,
                (delivery_channel, delivery_status, delivered_at, challenge_id),
            )
            row = cursor.fetchone()

    if row is None:
        return None
    return _row_to_otp_challenge(row)


def increment_otp_attempt_count_on_conn(
    conn: psycopg.Connection,
    challenge_id: UUID,
) -> int | None:
    """Increment attempt_count on an OTP challenge and return the updated count."""
    query = """
        UPDATE app_auth.customer_otp_challenges
        SET attempt_count = attempt_count + 1
        WHERE id = %s
        RETURNING attempt_count
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (challenge_id,))
        row = cursor.fetchone()

    if row is None:
        return None
    return int(row[0])


def invalidate_otp_challenge_by_id_on_conn(
    conn: psycopg.Connection,
    challenge_id: UUID,
) -> bool:
    """Invalidate a specific unconsumed OTP challenge by ID."""
    query = """
        UPDATE app_auth.customer_otp_challenges
        SET invalidated_at = GREATEST(NOW(), created_at)
        WHERE id = %s
          AND consumed_at IS NULL
          AND invalidated_at IS NULL
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (challenge_id,))
        return cursor.rowcount > 0


def consume_otp_challenge_on_conn(
    conn: psycopg.Connection,
    challenge_id: UUID,
) -> bool:
    """Atomically mark a valid, unexpired, unresolved OTP challenge as consumed once."""
    query = """
        UPDATE app_auth.customer_otp_challenges
        SET consumed_at = GREATEST(NOW(), created_at)
        WHERE id = %s
          AND consumed_at IS NULL
          AND invalidated_at IS NULL
          AND expires_at > GREATEST(NOW(), created_at)
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (challenge_id,))
        return cursor.rowcount == 1


def get_customer_by_mobile_on_conn(
    conn: psycopg.Connection,
    mobile_number: str,
    *,
    for_update: bool = False,
) -> CustomerRecord | None:
    """Retrieve a customer by normalized mobile number."""
    lock_clause = " FOR UPDATE" if for_update else ""
    query = f"""
        SELECT
            id,
            mobile_number,
            full_name,
            is_active,
            phone_verified_at,
            created_at,
            updated_at
        FROM app_auth.customers
        WHERE mobile_number = %s
        LIMIT 1{lock_clause}
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (mobile_number,))
        row = cursor.fetchone()

    if row is None:
        return None
    return _row_to_customer(row)


def upsert_verified_customer_on_conn(
    conn: psycopg.Connection,
    *,
    mobile_number: str,
    verified_at: datetime,
) -> CustomerRecord:
    """Insert a new verified customer (full_name=NULL) or refresh phone_verified_at.

    Never overwrites an existing customer's full_name or is_active flag.
    """
    query = """
        INSERT INTO app_auth.customers (
            mobile_number,
            full_name,
            is_active,
            phone_verified_at,
            created_at,
            updated_at
        )
        VALUES (%s, NULL, TRUE, %s, %s, %s)
        ON CONFLICT (mobile_number) DO UPDATE
        SET phone_verified_at = EXCLUDED.phone_verified_at,
            updated_at = EXCLUDED.updated_at
        RETURNING
            id,
            mobile_number,
            full_name,
            is_active,
            phone_verified_at,
            created_at,
            updated_at
    """
    with conn.cursor() as cursor:
        cursor.execute(
            query,
            (mobile_number, verified_at, verified_at, verified_at),
        )
        row = cursor.fetchone()

    if row is None:
        raise RuntimeError("Failed to retrieve verified customer record.")
    return _row_to_customer(row)


def get_customer_by_id_on_conn(
    conn: psycopg.Connection,
    customer_id: UUID,
    *,
    for_update: bool = False,
) -> CustomerRecord | None:
    """Retrieve a customer by UUID on an existing connection."""
    lock_clause = " FOR UPDATE" if for_update else ""
    query = f"""
        SELECT
            id,
            mobile_number,
            full_name,
            is_active,
            phone_verified_at,
            created_at,
            updated_at
        FROM app_auth.customers
        WHERE id = %s
        LIMIT 1{lock_clause}
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (customer_id,))
        row = cursor.fetchone()

    if row is None:
        return None
    return _row_to_customer(row)


def complete_customer_profile_on_conn(
    conn: psycopg.Connection,
    *,
    customer_id: UUID,
    full_name: str,
) -> CustomerRecord | None:
    """Set full_name for an active customer whose profile is not yet completed."""
    query = """
        UPDATE app_auth.customers
        SET full_name = %s,
            updated_at = NOW()
        WHERE id = %s
          AND full_name IS NULL
          AND is_active = TRUE
        RETURNING
            id,
            mobile_number,
            full_name,
            is_active,
            phone_verified_at,
            created_at,
            updated_at
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (full_name, customer_id))
        row = cursor.fetchone()

    if row is None:
        return None
    return _row_to_customer(row)


def update_customer_full_name(
    *,
    customer_id: UUID,
    full_name: str,
) -> CustomerRecord | None:
    """Update full_name for an active customer with an already-completed profile."""
    query = """
        UPDATE app_auth.customers
        SET full_name = %s,
            updated_at = NOW()
        WHERE id = %s
          AND full_name IS NOT NULL
          AND is_active = TRUE
        RETURNING
            id,
            mobile_number,
            full_name,
            is_active,
            phone_verified_at,
            created_at,
            updated_at
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (full_name, customer_id))
            row = cursor.fetchone()

    if row is None:
        return None
    return _row_to_customer(row)


def create_customer_session_on_conn(
    conn: psycopg.Connection,
    *,
    customer_id: UUID,
    token_hash: str,
    created_at: datetime,
    expires_at: datetime,
) -> CustomerSessionRecord:
    """Insert a new hashed customer session into app_auth.customer_sessions."""
    query = """
        INSERT INTO app_auth.customer_sessions (
            customer_id,
            token_hash,
            created_at,
            expires_at
        )
        VALUES (%s, %s, %s, %s)
        RETURNING id, customer_id, token_hash, created_at, expires_at, revoked_at
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (customer_id, token_hash, created_at, expires_at))
        row = cursor.fetchone()

    if row is None:
        raise RuntimeError("Failed to retrieve created customer session record.")
    return _row_to_customer_session(row)


def revoke_customer_session_by_id_on_conn(
    conn: psycopg.Connection,
    session_id: UUID,
) -> bool:
    """Revoke a specific customer session by its UUID."""
    query = """
        UPDATE app_auth.customer_sessions
        SET revoked_at = GREATEST(NOW(), created_at)
        WHERE id = %s
          AND revoked_at IS NULL
    """
    with conn.cursor() as cursor:
        cursor.execute(query, (session_id,))
        return cursor.rowcount > 0


def get_customer_session_by_token_hash(
    token_hash: str,
) -> CustomerSessionWithCustomerRecord | None:
    """Retrieve a customer session and its associated customer record by token hash."""
    query = """
        SELECT
            s.id,
            s.customer_id,
            s.created_at,
            s.expires_at,
            s.revoked_at,
            c.mobile_number,
            c.full_name,
            c.is_active,
            c.phone_verified_at
        FROM app_auth.customer_sessions AS s
        INNER JOIN app_auth.customers AS c
            ON c.id = s.customer_id
        WHERE s.token_hash = %s
        LIMIT 1
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (token_hash,))
            row = cursor.fetchone()

    if row is None:
        return None

    return CustomerSessionWithCustomerRecord(
        session_id=row[0],
        customer_id=row[1],
        created_at=row[2],
        expires_at=row[3],
        revoked_at=row[4],
        customer_mobile_number=row[5],
        customer_full_name=row[6],
        customer_is_active=row[7],
        customer_phone_verified_at=row[8],
    )


def revoke_customer_session_by_token_hash(token_hash: str) -> bool:
    """Idempotently revoke a customer session by its SHA-256 token hash."""
    query = """
        UPDATE app_auth.customer_sessions
        SET revoked_at = GREATEST(NOW(), created_at)
        WHERE token_hash = %s
          AND revoked_at IS NULL
    """
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (token_hash,))
            return cursor.rowcount > 0
