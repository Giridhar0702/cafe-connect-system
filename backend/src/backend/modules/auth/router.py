"""FastAPI router and session dependency for administrator authentication."""

import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
import psycopg

from backend.core import config
from backend.core.exceptions import (
    InvalidCredentialsError,
    RateLimitExceededError,
    UnauthenticatedAdminError,
    UntrustedOriginError,
)
from backend.core.security import BoundedLoginRateLimiter
from backend.modules.auth import service
from backend.modules.auth.schemas import (
    AdminLoginRequest,
    AdminLoginResponse,
    AdminMeResponse,
    AdminPublic,
)

logger = logging.getLogger(__name__)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
CSRF_HEADER_NAME = "X-CSRF-Protection"
CSRF_HEADER_EXPECTED_VALUE = "1"

# Bounded per-process rate limiter (not shared across multiple processes).
login_rate_limiter = BoundedLoginRateLimiter()

router = APIRouter(
    prefix="/api/v1/admin/auth",
    tags=["Admin Authentication"],
)


def _normalize_origin_value(raw_url_or_origin: str, *, allow_path: bool) -> str | None:
    """Extract normalized scheme://host[:port] from an Origin or Referer header."""
    candidate = raw_url_or_origin.strip()
    if not candidate or candidate.lower() == "null":
        return None

    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None

    if not allow_path and (
        parsed.path not in {"", "/"} or parsed.query or parsed.fragment
    ):
        return None

    return f"{parsed.scheme}://{parsed.netloc.lower()}"


def verify_trusted_origin(request: Request) -> None:
    """Reject browser login requests originating from untrusted origins (Login CSRF guard)."""
    trusted_origins = set(config.auth_config.trusted_origins)

    origin_header = request.headers.get("origin")
    if origin_header is not None:
        normalized_origin = _normalize_origin_value(
            origin_header, allow_path=False
        )
        if normalized_origin is None or normalized_origin not in trusted_origins:
            raise UntrustedOriginError()
        return

    referer_header = request.headers.get("referer")
    if referer_header is not None:
        normalized_referer_origin = _normalize_origin_value(
            referer_header, allow_path=True
        )
        if (
            normalized_referer_origin is None
            or normalized_referer_origin not in trusted_origins
        ):
            raise UntrustedOriginError()
        return

    sec_fetch_site = request.headers.get("sec-fetch-site")
    if sec_fetch_site is not None:
        if sec_fetch_site.strip().lower() not in {"same-origin", "none"}:
            raise UntrustedOriginError()


def require_csrf_protection(request: Request) -> None:
    """Reusable CSRF guard for cookie-authenticated administrative write endpoints.

    Combines trusted-origin verification with a required custom request header
    (`X-CSRF-Protection: 1`) that browsers cannot send cross-origin without
    passing an explicit CORS preflight check.
    """
    try:
        verify_trusted_origin(request)
    except UntrustedOriginError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc

    csrf_header = request.headers.get(CSRF_HEADER_NAME)
    if csrf_header is None or csrf_header.strip() != CSRF_HEADER_EXPECTED_VALUE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF protection header",
            headers=NO_STORE_HEADERS,
        )


def _get_client_identifier(request: Request) -> str:
    """Extract a direct client host identifier for rate limiting."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@router.post(
    "/login",
    response_model=AdminLoginResponse,
    status_code=status.HTTP_200_OK,
)
def login_admin(
    payload: AdminLoginRequest,
    request: Request,
    response: Response,
) -> AdminLoginResponse:
    """Authenticate an administrator and establish a server-side HttpOnly session cookie."""
    response.headers["Cache-Control"] = "no-store"

    try:
        verify_trusted_origin(request)
    except UntrustedOriginError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc

    try:
        login_rate_limiter.check_and_record(
            client_id=_get_client_identifier(request),
            username=payload.username,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={
                "Cache-Control": "no-store",
                "Retry-After": str(exc.retry_after_seconds),
            },
        ) from exc

    try:
        result = service.authenticate_admin(
            username=payload.username,
            password=payload.password.get_secret_value(),
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during administrator login (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    current_auth_config = config.auth_config
    max_age_seconds = max(
        1, int((result.expires_at - result.created_at).total_seconds())
    )

    response.set_cookie(
        key=current_auth_config.cookie_name,
        value=result.raw_token,
        max_age=max_age_seconds,
        expires=result.expires_at,
        path=current_auth_config.cookie_path,
        domain=None,
        secure=current_auth_config.cookie_secure,
        httponly=True,
        samesite="lax",
    )

    return AdminLoginResponse(
        message="Login successful",
        admin=result.admin,
    )


def require_admin(request: Request, response: Response) -> AdminPublic:
    """Reusable FastAPI dependency validating the server-side admin_session cookie."""
    response.headers["Cache-Control"] = "no-store"
    raw_token = request.cookies.get(config.auth_config.cookie_name)

    try:
        return service.validate_admin_session(raw_token)
    except UnauthenticatedAdminError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error during administrator session validation (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@router.get(
    "/me",
    response_model=AdminMeResponse,
    status_code=status.HTTP_200_OK,
)
def get_current_admin(
    response: Response,
    current_admin: AdminPublic = Depends(require_admin),
) -> AdminMeResponse:
    """Verify the current administrator session and return safe identity details."""
    response.headers["Cache-Control"] = "no-store"
    return AdminMeResponse(admin=current_admin)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf_protection)],
)
def logout_admin(request: Request) -> Response:
    """Revoke the current administrator session in PostgreSQL and clear the cookie."""
    current_auth_config = config.auth_config
    raw_token = request.cookies.get(current_auth_config.cookie_name)

    try:
        service.logout_admin_session(raw_token)
    except psycopg.Error as exc:
        logger.error(
            "Database error during administrator logout (%s).",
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
    response.delete_cookie(
        key=current_auth_config.cookie_name,
        path=current_auth_config.cookie_path,
        domain=None,
        secure=current_auth_config.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response
