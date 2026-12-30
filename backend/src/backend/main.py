"""FastAPI application entry point for the Cafe Connect backend."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.core import config
from backend.modules.auth.router import (
    CSRF_HEADER_NAME,
    router as admin_auth_router,
)
from backend.modules.categories.router import (
    admin_router as admin_categories_router,
    public_router as public_categories_router,
)
from backend.modules.customer_auth.router import (
    auth_router as customer_auth_router,
    profile_router as customer_profile_router,
)
from backend.modules.menu.router import (
    admin_router as admin_menu_router,
    public_router as public_menu_router,
)


def _sanitize_validation_errors(
    errors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Strip raw 'input' values from validation errors so secrets are never echoed."""
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        clean_error = {
            key: value for key, value in err.items() if key != "input"
        }
        ctx = clean_error.get("ctx")
        if isinstance(ctx, dict):
            clean_error["ctx"] = {
                k: (str(v) if isinstance(v, BaseException) else v)
                for k, v in ctx.items()
            }
        sanitized.append(clean_error)
    return sanitized


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title="Cafe Connect API",
        version="0.1.0",
    )

    # Credentialed CORS restricted strictly to configured trusted origins (no wildcards).
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.auth_config.trusted_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", CSRF_HEADER_NAME],
    )

    @application.exception_handler(RequestValidationError)
    def handle_request_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        headers: dict[str, str] = {}
        if request.url.path.startswith(("/api/v1/admin", "/api/v1/customer")):
            headers["Cache-Control"] = "no-store"

        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": _sanitize_validation_errors(list(exc.errors()))},
            headers=headers,
        )

    application.include_router(admin_auth_router)
    application.include_router(admin_categories_router)
    application.include_router(public_categories_router)
    application.include_router(admin_menu_router)
    application.include_router(public_menu_router)
    application.include_router(customer_auth_router)
    application.include_router(customer_profile_router)
    return application


app = create_app()
