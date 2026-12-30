"""FastAPI routers for administrator and public category management APIs."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
import psycopg

from backend.core.exceptions import (
    CategoryInUseError,
    CategoryNotFoundError,
    DuplicateCategoryNameError,
    InvalidCategoryReorderError,
)
from backend.modules.auth.router import (
    NO_STORE_HEADERS,
    require_admin,
    require_csrf_protection,
)
from backend.modules.categories import service
from backend.modules.categories.schemas import (
    AdminCategoryListResponse,
    AdminCategoryResponse,
    CategoryCreateRequest,
    CategoryReorderRequest,
    CategoryUpdateRequest,
    PublicCategoryListResponse,
)

logger = logging.getLogger(__name__)

admin_router = APIRouter(
    prefix="/api/v1/admin/categories",
    tags=["Admin Categories"],
)

public_router = APIRouter(
    prefix="/api/v1/categories",
    tags=["Categories"],
)


@admin_router.get(
    "",
    response_model=AdminCategoryListResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin)],
)
def list_admin_categories(response: Response) -> AdminCategoryListResponse:
    """Retrieve all categories ordered by display_order with total dish counts."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.get_admin_categories()
    except psycopg.Error as exc:
        logger.error(
            "Database error while listing admin categories (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Category service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.post(
    "",
    response_model=AdminCategoryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def create_admin_category(
    payload: CategoryCreateRequest,
    response: Response,
) -> AdminCategoryResponse:
    """Create a new category and assign the next display_order position."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.create_category(payload)
    except DuplicateCategoryNameError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while creating category (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Category service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


# Register static /reorder route before parameterized /{category_id} routes.
@admin_router.patch(
    "/reorder",
    response_model=AdminCategoryListResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def reorder_admin_categories(
    payload: CategoryReorderRequest,
    response: Response,
) -> AdminCategoryListResponse:
    """Persist a new display_order for all categories in a single transaction."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.reorder_categories(payload)
    except InvalidCategoryReorderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while reordering categories (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Category service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.patch(
    "/{category_id}",
    response_model=AdminCategoryResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def update_admin_category(
    category_id: UUID,
    payload: CategoryUpdateRequest,
    response: Response,
) -> AdminCategoryResponse:
    """Update an existing category name."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.update_category(category_id, payload)
    except CategoryNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except DuplicateCategoryNameError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while updating category (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Category service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.delete(
    "/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def delete_admin_category(category_id: UUID) -> Response:
    """Delete an unreferenced category safely."""
    try:
        service.delete_category(category_id)
    except CategoryNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except CategoryInUseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while deleting category (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Category service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers=NO_STORE_HEADERS,
    )


@public_router.get(
    "",
    response_model=PublicCategoryListResponse,
    status_code=status.HTTP_200_OK,
)
def list_public_categories() -> PublicCategoryListResponse:
    """Retrieve all customer-facing categories with active food counts."""
    try:
        return service.get_public_categories()
    except psycopg.Error as exc:
        logger.error(
            "Database error while listing public categories (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Category service temporarily unavailable",
        ) from exc
