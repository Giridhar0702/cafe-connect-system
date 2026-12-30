"""Synchronous HTTP client for the MiniMoth OTP REST API.

Official docs:
- https://minimoth.dev/docs/quickstart/
- https://minimoth.dev/docs/api-reference/
- https://minimoth.dev/docs/authentication/

Security guarantees:
- Always uses HTTPS with certificate verification enabled.
- Disables HTTP redirects so `X-Api-Key` can never be forwarded elsewhere.
- Disables automatic retries so ambiguous send/verify failures fail closed.
- Never logs or exposes API keys, OTP codes, raw provider error bodies,
  or MiniMoth-issued access/refresh tokens.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from urllib.parse import quote

import httpx

from backend.core import config
from backend.core.config import CustomerAuthConfig
from backend.core.exceptions import (
    OtpProviderError,
    OtpVerificationFailedError,
)

logger = logging.getLogger(__name__)

VALID_DELIVERY_CHANNELS = frozenset({"sms", "whatsapp"})
VALID_DELIVERY_STATUSES = frozenset({"queued", "delivered", "failed"})

GENERIC_UNAVAILABLE_MESSAGE = "OTP service is temporarily unavailable."
GENERIC_TIMEOUT_MESSAGE = "OTP service timed out. Please try again."
GENERIC_RATE_LIMIT_MESSAGE = "Too many OTP requests. Please try again later."
GENERIC_VERIFY_UNAVAILABLE_MESSAGE = (
    "OTP verification service is temporarily unavailable."
)
GENERIC_VERIFY_RATE_LIMIT_MESSAGE = (
    "Too many OTP verification attempts. Please try again later."
)


@dataclass(frozen=True)
class MiniMothSendOtpResult:
    """Validated result returned by MiniMoth POST /v1/otp/send."""

    otp_id: str
    expires_at: datetime
    used_sandbox_fallback: bool = False


@dataclass(frozen=True)
class MiniMothOtpStatusResult:
    """Validated delivery status returned by MiniMoth GET /v1/otp/status/{otp_id}."""

    delivery_channel: str | None
    delivery_status: str | None
    delivered_at: datetime | None


@dataclass(frozen=True)
class MiniMothVerifyOtpResult:
    """Proof of successful OTP verification without retaining provider tokens."""

    verified: bool


def _resolve_and_validate_config(
    cfg: CustomerAuthConfig | None,
) -> CustomerAuthConfig:
    active_cfg = cfg if cfg is not None else config.customer_auth_config

    if not active_cfg.minimoth_base_url.startswith("https://"):
        logger.error("MiniMoth configuration error: base URL must use HTTPS.")
        raise OtpProviderError(GENERIC_UNAVAILABLE_MESSAGE, status_code=503)

    if not active_cfg.minimoth_api_key:
        logger.error("MiniMoth API key is not configured.")
        raise OtpProviderError(GENERIC_UNAVAILABLE_MESSAGE, status_code=503)

    # Defense-in-depth check preventing test keys or test mode in production.
    if active_cfg.app_env == "production" and (
        active_cfg.minimoth_mode != "live"
        or active_cfg.minimoth_api_key.startswith("mm_test_")
        or not active_cfg.minimoth_api_key.startswith("mm_live_")
    ):
        logger.error("MiniMoth production configuration rejected non-live mode or key.")
        raise OtpProviderError(GENERIC_UNAVAILABLE_MESSAGE, status_code=503)

    return active_cfg


def _create_http_client(timeout_seconds: int) -> httpx.Client:
    """Construct a strict HTTPS client with no redirects and zero automatic retries."""
    transport = httpx.HTTPTransport(retries=0)
    return httpx.Client(
        timeout=httpx.Timeout(timeout_seconds),
        verify=True,
        follow_redirects=False,
        transport=transport,
    )


def _build_headers(api_key: str, *, include_json_content_type: bool) -> dict[str, str]:
    headers = {
        "X-Api-Key": api_key,
        "Accept": "application/json",
    }
    if include_json_content_type:
        headers["Content-Type"] = "application/json"
    return headers


def _parse_iso_datetime_utc(raw_value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    if not isinstance(raw_value, str):
        return None
    candidate = raw_value.strip()
    if not candidate:
        return None
    if candidate.endswith(("Z", "z")):
        candidate = f"{candidate[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_retry_after(response: httpx.Response) -> int | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        seconds = int(raw.strip())
    except ValueError:
        return None
    return max(1, seconds)


def _parse_json_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload: Any = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def send_otp(
    phone: str,
    *,
    cfg: CustomerAuthConfig | None = None,
) -> MiniMothSendOtpResult:
    """Request an OTP via POST https://api.minimoth.dev/v1/otp/send."""
    active_cfg = _resolve_and_validate_config(cfg)
    url = f"{active_cfg.minimoth_base_url.rstrip('/')}/otp/send"

    try:
        with _create_http_client(active_cfg.minimoth_request_timeout) as client:
            response = client.post(
                url,
                headers=_build_headers(
                    active_cfg.minimoth_api_key, include_json_content_type=True
                ),
                json={"phone": phone},
            )
    except httpx.TimeoutException as exc:
        logger.warning("MiniMoth send OTP timed out (%s).", type(exc).__name__)
        raise OtpProviderError(
            GENERIC_TIMEOUT_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        ) from exc
    except httpx.RequestError as exc:
        logger.warning(
            "MiniMoth send OTP network error (%s).", type(exc).__name__
        )
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        ) from exc

    status_code = response.status_code

    if status_code == 429:
        retry_after = _parse_retry_after(response)
        logger.warning("MiniMoth send OTP returned HTTP 429.")
        raise OtpProviderError(
            GENERIC_RATE_LIMIT_MESSAGE,
            status_code=429,
            retry_after_seconds=retry_after,
            is_rate_limited=True,
            is_ambiguous=False,
        )

    if 500 <= status_code <= 599:
        logger.error("MiniMoth send OTP returned HTTP %d.", status_code)
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    if not (200 <= status_code <= 299):
        logger.error("MiniMoth send OTP returned HTTP %d.", status_code)
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=False,
        )

    payload = _parse_json_object(response)
    if payload is None:
        logger.error("MiniMoth send OTP returned malformed JSON response.")
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    otp_id = payload.get("otp_id")
    if not isinstance(otp_id, str) or not otp_id.strip():
        logger.error("MiniMoth send OTP response missing valid otp_id.")
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    expires_at = _parse_iso_datetime_utc(payload.get("expires_at"))
    used_sandbox_fallback = False

    if expires_at is None:
        # Allow fallback ONLY in development + test mode when sandbox omits expires_at.
        if (
            active_cfg.app_env == "development"
            and active_cfg.minimoth_mode == "test"
            and payload.get("expires_at") is None
        ):
            expires_at = datetime.now(timezone.utc) + timedelta(
                minutes=active_cfg.sandbox_otp_fallback_validity_minutes
            )
            used_sandbox_fallback = True
        else:
            logger.error("MiniMoth send OTP response missing valid expires_at.")
            raise OtpProviderError(
                GENERIC_UNAVAILABLE_MESSAGE,
                status_code=503,
                is_ambiguous=True,
            )

    return MiniMothSendOtpResult(
        otp_id=otp_id.strip(),
        expires_at=expires_at,
        used_sandbox_fallback=used_sandbox_fallback,
    )


def get_otp_status(
    otp_id: str,
    *,
    cfg: CustomerAuthConfig | None = None,
) -> MiniMothOtpStatusResult:
    """Check OTP delivery status via GET https://api.minimoth.dev/v1/otp/status/{otp_id}."""
    active_cfg = _resolve_and_validate_config(cfg)
    encoded_otp_id = quote(otp_id, safe="")
    url = f"{active_cfg.minimoth_base_url.rstrip('/')}/otp/status/{encoded_otp_id}"

    try:
        with _create_http_client(active_cfg.minimoth_request_timeout) as client:
            response = client.get(
                url,
                headers=_build_headers(
                    active_cfg.minimoth_api_key, include_json_content_type=False
                ),
            )
    except httpx.TimeoutException as exc:
        logger.warning("MiniMoth OTP status timed out (%s).", type(exc).__name__)
        raise OtpProviderError(
            GENERIC_TIMEOUT_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        ) from exc
    except httpx.RequestError as exc:
        logger.warning(
            "MiniMoth OTP status network error (%s).", type(exc).__name__
        )
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        ) from exc

    status_code = response.status_code

    if status_code == 429:
        retry_after = _parse_retry_after(response)
        logger.warning("MiniMoth OTP status returned HTTP 429.")
        raise OtpProviderError(
            GENERIC_RATE_LIMIT_MESSAGE,
            status_code=429,
            retry_after_seconds=retry_after,
            is_rate_limited=True,
        )

    if status_code == 404:
        logger.warning("MiniMoth OTP status returned HTTP 404.")
        raise OtpProviderError(
            "OTP delivery status is unavailable.",
            status_code=404,
            is_ambiguous=False,
        )

    if not (200 <= status_code <= 299):
        logger.error("MiniMoth OTP status returned HTTP %d.", status_code)
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=(500 <= status_code <= 599),
        )

    payload = _parse_json_object(response)
    if payload is None:
        logger.error("MiniMoth OTP status returned malformed JSON response.")
        raise OtpProviderError(
            GENERIC_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    raw_channel = payload.get("channel")
    normalized_channel: str | None = None
    if isinstance(raw_channel, str):
        candidate = raw_channel.strip().lower()
        if candidate in VALID_DELIVERY_CHANNELS:
            normalized_channel = candidate

    raw_status = payload.get("status")
    normalized_status: str | None = None
    if isinstance(raw_status, str):
        candidate = raw_status.strip().lower()
        if candidate in VALID_DELIVERY_STATUSES:
            normalized_status = candidate

    delivered_at = _parse_iso_datetime_utc(payload.get("delivered_at"))

    return MiniMothOtpStatusResult(
        delivery_channel=normalized_channel,
        delivery_status=normalized_status,
        delivered_at=delivered_at,
    )


def verify_otp(
    phone: str,
    code: str,
    *,
    cfg: CustomerAuthConfig | None = None,
) -> MiniMothVerifyOtpResult:
    """Verify an OTP via POST https://api.minimoth.dev/v1/otp/verify.

    Provider-issued access_token and refresh_token are checked strictly as proof
    of verification and immediately discarded — never stored, returned, or logged.
    """
    active_cfg = _resolve_and_validate_config(cfg)
    url = f"{active_cfg.minimoth_base_url.rstrip('/')}/otp/verify"

    try:
        with _create_http_client(active_cfg.minimoth_request_timeout) as client:
            response = client.post(
                url,
                headers=_build_headers(
                    active_cfg.minimoth_api_key, include_json_content_type=True
                ),
                json={"phone": phone, "code": code},
            )
    except httpx.TimeoutException as exc:
        logger.warning("MiniMoth verify OTP timed out (%s).", type(exc).__name__)
        raise OtpProviderError(
            GENERIC_VERIFY_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        ) from exc
    except httpx.RequestError as exc:
        logger.warning(
            "MiniMoth verify OTP network error (%s).", type(exc).__name__
        )
        raise OtpProviderError(
            GENERIC_VERIFY_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        ) from exc

    status_code = response.status_code

    if status_code == 429:
        retry_after = _parse_retry_after(response)
        logger.warning("MiniMoth verify OTP returned HTTP 429.")
        raise OtpProviderError(
            GENERIC_VERIFY_RATE_LIMIT_MESSAGE,
            status_code=429,
            retry_after_seconds=retry_after,
            is_rate_limited=True,
            is_ambiguous=False,
        )

    if status_code in {400, 401, 422}:
        raise OtpVerificationFailedError("Invalid or expired OTP code.")

    if 500 <= status_code <= 599:
        logger.error("MiniMoth verify OTP returned HTTP %d.", status_code)
        raise OtpProviderError(
            GENERIC_VERIFY_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    if not (200 <= status_code <= 299):
        logger.error("MiniMoth verify OTP returned HTTP %d.", status_code)
        raise OtpProviderError(
            GENERIC_VERIFY_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    payload = _parse_json_object(response)
    if payload is None:
        logger.error("MiniMoth verify OTP returned malformed JSON response.")
        raise OtpProviderError(
            GENERIC_VERIFY_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    has_valid_tokens = (
        isinstance(access_token, str)
        and bool(access_token.strip())
        and isinstance(refresh_token, str)
        and bool(refresh_token.strip())
    )
    if not has_valid_tokens:
        logger.error("MiniMoth verify OTP response missing expected verification tokens.")
        raise OtpProviderError(
            GENERIC_VERIFY_UNAVAILABLE_MESSAGE,
            status_code=503,
            is_ambiguous=True,
        )

    # Discard provider tokens immediately — do not return, store, or log them.
    return MiniMothVerifyOtpResult(verified=True)
