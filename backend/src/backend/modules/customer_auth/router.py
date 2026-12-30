"""FastAPI routers and authorization dependencies for customer authentication."""

from datetime import datetime
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
import psycopg

from backend.core import config
from backend.core.exceptions import (
    CustomerAccountDisabledError,
    IncompleteCustomerProfileError,
    OtpChallengeInvalidError,
    OtpChallengeNotFoundError,
    OtpCooldownError,
    OtpMaxAttemptsExceededError,
    OtpProviderError,
    OtpRateLimitExceededError,
    OtpVerificationFailedError,
    ProfileAlreadyCompletedError,
    RateLimitExceededError,
    UnauthenticatedCustomerError,
)
from backend.core.security import BoundedSlidingWindowRateLimiter
from backend.modules.auth.router import (
    NO_STORE_HEADERS,
    require_csrf_protection,
)
from backend.modules.customer_auth import service
from backend.modules.customer_auth.schemas import (
    CompleteProfileRequest,
    CustomerMeResponse,
    CustomerProfileDetail,
    CustomerProfileResponse,
    CustomerSummary,
    OtpStatusResponse,
    SendOtpRequest,
    SendOtpResponse,
    UpdateCustomerProfileRequest,
    VerifyOtpRequest,
    VerifyOtpResponse,
)

logger = logging.getLogger(__name__)

# Bounded per-process in-memory rate limiters (not shared across worker processes;
# production multi-worker deployments must enforce shared/gateway rate limiting).
otp_send_ip_rate_limiter = BoundedSlidingWindowRateLimiter()
otp_verify_rate_limiter = BoundedSlidingWindowRateLimiter()
otp_status_rate_limiter = BoundedSlidingWindowRateLimiter()

OTP_SEND_IP_MAX_REQUESTS = 10
OTP_SEND_IP_WINDOW_SECONDS = 600.0
OTP_VERIFY_IP_MAX_REQUESTS = 30
OTP_VERIFY_IP_WINDOW_SECONDS = 600.0
OTP_STATUS_IP_MAX_REQUESTS = 30
OTP_STATUS_IP_WINDOW_SECONDS = 60.0

auth_router = APIRouter(
    prefix="/api/v1/customer/auth",
    tags=["Customer Authentication"],
)

profile_router = APIRouter(
    prefix="/api/v1/customer",
    tags=["Customer Profile"],
)


def _get_client_identifier(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _set_customer_session_cookie(
    response: Response,
    *,
    raw_token: str,
    created_at: datetime,
    expires_at: datetime,
) -> None:
    cfg = config.customer_auth_config
    max_age_seconds = max(1, int((expires_at - created_at).total_seconds()))
    response.set_cookie(
        key=cfg.cookie_name,
        value=raw_token,
        max_age=max_age_seconds,
        expires=expires_at,
        path=cfg.cookie_path,
        domain=None,
        secure=cfg.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _clear_customer_session_cookie(response: Response) -> None:
    cfg = config.customer_auth_config
    response.delete_cookie(
        key=cfg.cookie_name,
        path=cfg.cookie_path,
        domain=None,
        secure=cfg.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _rate_limit_headers(retry_after_seconds: int | None) -> dict[str, str]:
    headers = dict(NO_STORE_HEADERS)
    if retry_after_seconds is not None:
        headers["Retry-After"] = str(max(1, retry_after_seconds))
    return headers


def _get_authenticated_customer_session(
    request: Request,
    response: Response,
) -> service.AuthenticatedCustomerSession:
    response.headers["Cache-Control"] = "no-store"
    raw_token = request.cookies.get(config.customer_auth_config.cookie_name)

    try:
        return service.validate_customer_session(raw_token)
    except UnauthenticatedCustomerError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer session validation (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


def require_customer(
    session: service.AuthenticatedCustomerSession = Depends(
        _get_authenticated_customer_session
    ),
) -> CustomerProfileDetail:
    """Reusable FastAPI dependency validating an active customer session cookie."""
    return session.customer


def require_completed_customer(
    current_customer: CustomerProfileDetail = Depends(require_customer),
) -> CustomerProfileDetail:
    """Reusable FastAPI dependency additionally requiring a completed customer profile."""
    if not current_customer.profile_completed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(IncompleteCustomerProfileError()),
            headers=NO_STORE_HEADERS,
        )
    return current_customer


@auth_router.post(
    "/send-otp",
    response_model=SendOtpResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_csrf_protection)],
)
def send_otp(
    payload: SendOtpRequest,
    request: Request,
    response: Response,
) -> SendOtpResponse:
    """Send a customer OTP via MiniMoth and record an internal challenge."""
    response.headers["Cache-Control"] = "no-store"
    client_id = _get_client_identifier(request)

    try:
        otp_send_ip_rate_limiter.check_and_record(
            f"send:ip:{client_id}",
            max_requests=OTP_SEND_IP_MAX_REQUESTS,
            window_seconds=OTP_SEND_IP_WINDOW_SECONDS,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many OTP requests. Please try again later.",
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc

    try:
        result = service.send_customer_otp(payload.mobile_number)
    except (OtpCooldownError, OtpRateLimitExceededError) as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc
    except OtpProviderError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer send OTP (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    return SendOtpResponse(
        message="OTP requested successfully",
        challenge_id=result.challenge_id,
        expires_at=result.expires_at,
        resend_after_seconds=result.resend_after_seconds,
    )


@auth_router.get(
    "/otp-status/{challenge_id}",
    response_model=OtpStatusResponse,
    status_code=status.HTTP_200_OK,
)
def get_otp_status(
    challenge_id: UUID,
    request: Request,
    response: Response,
) -> OtpStatusResponse:
    """Return safe delivery status for an OTP challenge without exposing provider IDs."""
    response.headers["Cache-Control"] = "no-store"
    client_id = _get_client_identifier(request)

    try:
        otp_status_rate_limiter.check_and_record(
            f"status:ip:{client_id}",
            max_requests=OTP_STATUS_IP_MAX_REQUESTS,
            window_seconds=OTP_STATUS_IP_WINDOW_SECONDS,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many status requests. Please try again later.",
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc

    try:
        result = service.get_customer_otp_status(challenge_id)
    except OtpChallengeNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except OtpProviderError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer OTP status lookup (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    return OtpStatusResponse(
        challenge_id=result.challenge_id,
        delivery_channel=result.delivery_channel,
        delivery_status=result.delivery_status,
        delivered_at=result.delivered_at,
        expires_at=result.expires_at,
    )


@auth_router.post(
    "/verify-otp",
    response_model=VerifyOtpResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_csrf_protection)],
)
def verify_otp(
    payload: VerifyOtpRequest,
    request: Request,
    response: Response,
) -> VerifyOtpResponse:
    """Verify an OTP code via MiniMoth and establish a customer_session cookie."""
    response.headers["Cache-Control"] = "no-store"
    client_id = _get_client_identifier(request)

    try:
        otp_verify_rate_limiter.check_and_record(
            f"verify:ip:{client_id}",
            max_requests=OTP_VERIFY_IP_MAX_REQUESTS,
            window_seconds=OTP_VERIFY_IP_WINDOW_SECONDS,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many OTP verification attempts. Please try again later.",
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc

    try:
        result = service.verify_customer_otp(
            challenge_id=payload.challenge_id,
            code=payload.code.get_secret_value(),
        )
    except OtpMaxAttemptsExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except (
        OtpChallengeInvalidError,
        OtpVerificationFailedError,
        CustomerAccountDisabledError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except OtpProviderError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
            headers=_rate_limit_headers(exc.retry_after_seconds),
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer OTP verification (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    _set_customer_session_cookie(
        response,
        raw_token=result.raw_token,
        created_at=result.created_at,
        expires_at=result.expires_at,
    )

    message = (
        "Login successful"
        if result.profile_completed
        else "Mobile number verified"
    )
    return VerifyOtpResponse(
        message=message,
        profile_completed=result.profile_completed,
        customer=result.customer,
    )


@auth_router.post(
    "/complete-profile",
    response_model=CustomerProfileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_csrf_protection)],
)
def complete_profile(
    payload: CompleteProfileRequest,
    response: Response,
    auth_session: service.AuthenticatedCustomerSession = Depends(
        _get_authenticated_customer_session
    ),
) -> CustomerProfileResponse:
    """Complete an onboarding customer's full name and rotate to a regular session."""
    response.headers["Cache-Control"] = "no-store"

    try:
        result = service.complete_customer_profile(
            session_id=auth_session.session_id,
            customer_id=auth_session.customer.id,
            full_name=payload.full_name,
        )
    except ProfileAlreadyCompletedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except UnauthenticatedCustomerError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer profile completion (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    _set_customer_session_cookie(
        response,
        raw_token=result.raw_token,
        created_at=result.created_at,
        expires_at=result.expires_at,
    )

    return CustomerProfileResponse(
        message="Profile completed successfully",
        profile_completed=True,
        customer=result.customer,
    )


@auth_router.get(
    "/me",
    response_model=CustomerMeResponse,
    status_code=status.HTTP_200_OK,
)
def get_current_customer(
    response: Response,
    current_customer: CustomerProfileDetail = Depends(require_customer),
) -> CustomerMeResponse:
    """Return the authenticated customer's profile and onboarding status."""
    response.headers["Cache-Control"] = "no-store"
    return CustomerMeResponse(customer=current_customer)


@auth_router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf_protection)],
)
def logout_customer(request: Request) -> Response:
    """Revoke the current customer session in PostgreSQL and clear the cookie."""
    raw_token = request.cookies.get(config.customer_auth_config.cookie_name)

    try:
        service.logout_customer_session(raw_token)
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer logout (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    response = Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers=NO_STORE_HEADERS,
    )
    _clear_customer_session_cookie(response)
    return response


@profile_router.patch(
    "/profile",
    response_model=CustomerProfileResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_csrf_protection)],
)
def update_customer_profile(
    payload: UpdateCustomerProfileRequest,
    response: Response,
    current_customer: CustomerProfileDetail = Depends(
        require_completed_customer
    ),
) -> CustomerProfileResponse:
    """Update the authenticated completed customer's full name only."""
    response.headers["Cache-Control"] = "no-store"

    try:
        updated = service.update_customer_profile(
            customer_id=current_customer.id,
            full_name=payload.full_name,
        )
    except UnauthenticatedCustomerError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during customer profile update (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    return CustomerProfileResponse(
        message="Profile updated successfully",
        profile_completed=updated.profile_completed,
        customer=CustomerSummary(
            id=updated.id,
            mobile_number=updated.mobile_number,
            full_name=updated.full_name,
        ),
    )
