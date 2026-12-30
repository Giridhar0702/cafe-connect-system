"""Business logic for customer OTP authentication, onboarding, and session management."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
from uuid import UUID

from backend.core import config
from backend.core.exceptions import (
    CustomerAccountDisabledError,
    OtpChallengeInvalidError,
    OtpChallengeNotFoundError,
    OtpCooldownError,
    OtpMaxAttemptsExceededError,
    OtpProviderError,
    OtpRateLimitExceededError,
    OtpVerificationFailedError,
    ProfileAlreadyCompletedError,
    UnauthenticatedCustomerError,
)
from backend.core.security import generate_session_token, hash_session_token
from backend.db.connection import get_db_connection
from backend.integrations import minimoth
from backend.modules.customer_auth import repository
from backend.modules.customer_auth.schemas import (
    CustomerProfileDetail,
    CustomerSummary,
)

MAX_RAW_SESSION_TOKEN_LENGTH = 512
OTP_SEND_RATE_WINDOW_SECONDS = 600  # 10 minutes
DEFAULT_OTP_PROVIDER = "minimoth"


@dataclass(frozen=True)
class SendOtpResult:
    """Safe result returned to the router after creating an OTP challenge."""

    challenge_id: UUID
    expires_at: datetime
    resend_after_seconds: int


@dataclass(frozen=True)
class OtpStatusResult:
    """Safe delivery status fields returned to the router."""

    challenge_id: UUID
    delivery_channel: str | None
    delivery_status: str | None
    delivered_at: datetime | None
    expires_at: datetime


@dataclass(frozen=True)
class VerifyOtpSessionResult:
    """Internal result containing customer identity and newly created session token."""

    customer: CustomerSummary
    profile_completed: bool
    raw_token: str = field(repr=False)
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class CompletedProfileSessionResult:
    """Internal result after profile completion replaces the onboarding session."""

    customer: CustomerSummary
    raw_token: str = field(repr=False)
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class AuthenticatedCustomerSession:
    """Validated customer session context used by FastAPI dependencies."""

    session_id: UUID
    customer: CustomerProfileDetail


def _to_customer_summary(record: repository.CustomerRecord) -> CustomerSummary:
    return CustomerSummary(
        id=record.id,
        mobile_number=record.mobile_number,
        full_name=record.full_name,
    )


def _to_customer_profile_detail(
    record: repository.CustomerRecord,
) -> CustomerProfileDetail:
    return CustomerProfileDetail(
        id=record.id,
        mobile_number=record.mobile_number,
        full_name=record.full_name,
        phone_verified=True,
        phone_verified_at=record.phone_verified_at,
        profile_completed=record.full_name is not None,
    )


def _compute_session_expiration(
    *,
    created_at: datetime,
    profile_completed: bool,
) -> datetime:
    cfg = config.customer_auth_config
    if profile_completed:
        return created_at + timedelta(days=cfg.session_lifetime_days)
    return created_at + timedelta(minutes=cfg.onboarding_session_minutes)


def _check_db_send_limits(
    *,
    recent_timestamps: list[datetime],
    now_utc: datetime,
    cooldown_seconds: int,
    max_sends_per_10_minutes: int,
) -> None:
    if not recent_timestamps:
        return

    most_recent = recent_timestamps[0]
    elapsed_since_last = (now_utc - most_recent).total_seconds()
    if elapsed_since_last < cooldown_seconds:
        retry_after = max(1, math.ceil(cooldown_seconds - elapsed_since_last))
        raise OtpCooldownError(retry_after_seconds=retry_after)

    if len(recent_timestamps) >= max_sends_per_10_minutes:
        oldest_in_window = recent_timestamps[max_sends_per_10_minutes - 1]
        remaining = OTP_SEND_RATE_WINDOW_SECONDS - (
            now_utc - oldest_in_window
        ).total_seconds()
        retry_after = max(1, math.ceil(remaining))
        raise OtpRateLimitExceededError(retry_after_seconds=retry_after)


def send_customer_otp(mobile_number: str) -> SendOtpResult:
    """Validate quotas, serialize per mobile, call MiniMoth, and record OTP challenge."""
    cfg = config.customer_auth_config
    now_utc = datetime.now(timezone.utc)
    window_start = now_utc - timedelta(seconds=OTP_SEND_RATE_WINDOW_SECONDS)

    with get_db_connection() as conn:
        repository.acquire_mobile_otp_lock(conn, mobile_number)

        recent_timestamps = repository.list_recent_otp_challenge_timestamps_on_conn(
            conn, mobile_number, since=window_start
        )
        _check_db_send_limits(
            recent_timestamps=recent_timestamps,
            now_utc=now_utc,
            cooldown_seconds=cfg.otp_resend_cooldown_seconds,
            max_sends_per_10_minutes=cfg.otp_max_sends_per_10_minutes,
        )

        try:
            provider_result = minimoth.send_otp(mobile_number, cfg=cfg)
        except OtpProviderError as exc:
            if exc.is_ambiguous:
                # Ambiguous delivery result: fail closed so no stale challenge can be accepted.
                repository.invalidate_pending_otp_challenges_on_conn(conn, mobile_number)
                conn.commit()
            raise

        created_at = datetime.now(timezone.utc)
        expires_at = provider_result.expires_at
        if expires_at <= created_at:
            repository.invalidate_pending_otp_challenges_on_conn(conn, mobile_number)
            conn.commit()
            raise OtpProviderError(
                "OTP service is temporarily unavailable.",
                status_code=503,
                is_ambiguous=True,
            )

        # Invalidate any prior unresolved challenge before inserting the new one.
        repository.invalidate_pending_otp_challenges_on_conn(conn, mobile_number)
        challenge = repository.create_otp_challenge_on_conn(
            conn,
            mobile_number=mobile_number,
            provider=DEFAULT_OTP_PROVIDER,
            provider_otp_id=provider_result.otp_id,
            created_at=created_at,
            expires_at=expires_at,
        )

    return SendOtpResult(
        challenge_id=challenge.id,
        expires_at=challenge.expires_at,
        resend_after_seconds=cfg.otp_resend_cooldown_seconds,
    )


def get_customer_otp_status(challenge_id: UUID) -> OtpStatusResult:
    """Fetch MiniMoth delivery status for an internal challenge UUID and persist it."""
    challenge = repository.get_otp_challenge_by_id(challenge_id)
    if challenge is None:
        raise OtpChallengeNotFoundError()

    status_result = minimoth.get_otp_status(
        challenge.provider_otp_id,
        cfg=config.customer_auth_config,
    )

    updated = repository.update_otp_delivery_status(
        challenge.id,
        delivery_channel=status_result.delivery_channel,
        delivery_status=status_result.delivery_status,
        delivered_at=status_result.delivered_at,
    )
    if updated is None:
        raise OtpChallengeNotFoundError()

    return OtpStatusResult(
        challenge_id=updated.id,
        delivery_channel=updated.delivery_channel,
        delivery_status=updated.delivery_status,
        delivered_at=updated.delivered_at,
        expires_at=updated.expires_at,
    )


def verify_customer_otp(
    *,
    challenge_id: UUID,
    code: str,
) -> VerifyOtpSessionResult:
    """Verify an OTP challenge via MiniMoth and establish a server-side customer session."""
    cfg = config.customer_auth_config

    with get_db_connection() as conn:
        initial_challenge = repository.get_otp_challenge_by_id_on_conn(
            conn, challenge_id, for_update=False
        )
        if initial_challenge is None:
            raise OtpChallengeInvalidError()

        # Serialize send/resend/verify operations per normalized mobile number.
        repository.acquire_mobile_otp_lock(conn, initial_challenge.mobile_number)

        challenge = repository.get_otp_challenge_by_id_on_conn(
            conn, challenge_id, for_update=True
        )
        if challenge is None:
            raise OtpChallengeInvalidError()

        if challenge.consumed_at is not None or challenge.invalidated_at is not None:
            raise OtpChallengeInvalidError()

        now_utc = datetime.now(timezone.utc)
        if challenge.expires_at <= now_utc:
            raise OtpChallengeInvalidError()

        if challenge.attempt_count >= cfg.otp_max_verify_attempts:
            repository.invalidate_otp_challenge_by_id_on_conn(conn, challenge.id)
            conn.commit()
            raise OtpMaxAttemptsExceededError()

        # Durably record this verification attempt before calling MiniMoth.
        new_attempt_count = repository.increment_otp_attempt_count_on_conn(
            conn, challenge.id
        )
        if new_attempt_count is None:
            raise OtpChallengeInvalidError()

        try:
            # Always use the mobile number stored on the challenge, never client input.
            verification_result = minimoth.verify_otp(
                challenge.mobile_number,
                code,
                cfg=cfg,
            )
            if not verification_result.verified:
                raise OtpVerificationFailedError()
        except OtpVerificationFailedError:
            if new_attempt_count >= cfg.otp_max_verify_attempts:
                repository.invalidate_otp_challenge_by_id_on_conn(conn, challenge.id)
                conn.commit()
                raise OtpMaxAttemptsExceededError()
            conn.commit()
            raise
        except OtpProviderError as exc:
            if exc.is_ambiguous:
                repository.invalidate_otp_challenge_by_id_on_conn(conn, challenge.id)
            conn.commit()
            raise

        consumed = repository.consume_otp_challenge_on_conn(conn, challenge.id)
        if not consumed:
            raise OtpChallengeInvalidError()

        existing_customer = repository.get_customer_by_mobile_on_conn(
            conn, challenge.mobile_number, for_update=True
        )
        if existing_customer is not None and not existing_customer.is_active:
            # Commit OTP consumption so the code cannot be replayed, but issue no session.
            conn.commit()
            raise CustomerAccountDisabledError()

        verified_at = datetime.now(timezone.utc)
        customer = repository.upsert_verified_customer_on_conn(
            conn,
            mobile_number=challenge.mobile_number,
            verified_at=verified_at,
        )

        profile_completed = customer.full_name is not None
        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        session_created_at = datetime.now(timezone.utc)
        session_expires_at = _compute_session_expiration(
            created_at=session_created_at,
            profile_completed=profile_completed,
        )

        session = repository.create_customer_session_on_conn(
            conn,
            customer_id=customer.id,
            token_hash=token_hash,
            created_at=session_created_at,
            expires_at=session_expires_at,
        )

    return VerifyOtpSessionResult(
        customer=_to_customer_summary(customer),
        profile_completed=profile_completed,
        raw_token=raw_token,
        created_at=session.created_at,
        expires_at=session.expires_at,
    )


def validate_customer_session(raw_token: str | None) -> AuthenticatedCustomerSession:
    """Validate a customer_session cookie token and return session + customer details."""
    if (
        not raw_token
        or not isinstance(raw_token, str)
        or len(raw_token) > MAX_RAW_SESSION_TOKEN_LENGTH
    ):
        raise UnauthenticatedCustomerError()

    token_hash = hash_session_token(raw_token)
    session_record = repository.get_customer_session_by_token_hash(token_hash)

    if session_record is None:
        raise UnauthenticatedCustomerError()
    if session_record.revoked_at is not None:
        raise UnauthenticatedCustomerError()

    now_utc = datetime.now(timezone.utc)
    if session_record.expires_at <= now_utc:
        raise UnauthenticatedCustomerError()
    if not session_record.customer_is_active:
        raise UnauthenticatedCustomerError()

    return AuthenticatedCustomerSession(
        session_id=session_record.session_id,
        customer=CustomerProfileDetail(
            id=session_record.customer_id,
            mobile_number=session_record.customer_mobile_number,
            full_name=session_record.customer_full_name,
            phone_verified=True,
            phone_verified_at=session_record.customer_phone_verified_at,
            profile_completed=session_record.customer_full_name is not None,
        ),
    )


def complete_customer_profile(
    *,
    session_id: UUID,
    customer_id: UUID,
    full_name: str,
) -> CompletedProfileSessionResult:
    """Complete an onboarding customer's profile and rotate to a regular session."""
    with get_db_connection() as conn:
        customer = repository.get_customer_by_id_on_conn(
            conn, customer_id, for_update=True
        )
        if customer is None or not customer.is_active:
            raise UnauthenticatedCustomerError()
        if customer.full_name is not None:
            raise ProfileAlreadyCompletedError()

        updated_customer = repository.complete_customer_profile_on_conn(
            conn,
            customer_id=customer_id,
            full_name=full_name,
        )
        if updated_customer is None:
            raise ProfileAlreadyCompletedError()

        repository.revoke_customer_session_by_id_on_conn(conn, session_id)

        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        session_created_at = datetime.now(timezone.utc)
        session_expires_at = _compute_session_expiration(
            created_at=session_created_at,
            profile_completed=True,
        )

        new_session = repository.create_customer_session_on_conn(
            conn,
            customer_id=updated_customer.id,
            token_hash=token_hash,
            created_at=session_created_at,
            expires_at=session_expires_at,
        )

    return CompletedProfileSessionResult(
        customer=_to_customer_summary(updated_customer),
        raw_token=raw_token,
        created_at=new_session.created_at,
        expires_at=new_session.expires_at,
    )


def update_customer_profile(
    *,
    customer_id: UUID,
    full_name: str,
) -> CustomerProfileDetail:
    """Update the authenticated completed customer's full_name."""
    updated = repository.update_customer_full_name(
        customer_id=customer_id,
        full_name=full_name,
    )
    if updated is None:
        raise UnauthenticatedCustomerError()
    return _to_customer_profile_detail(updated)


def logout_customer_session(raw_token: str | None) -> bool:
    """Idempotently revoke a customer session by its raw cookie token."""
    if (
        not raw_token
        or not isinstance(raw_token, str)
        or len(raw_token) > MAX_RAW_SESSION_TOKEN_LENGTH
    ):
        return False

    token_hash = hash_session_token(raw_token)
    return repository.revoke_customer_session_by_token_hash(token_hash)
