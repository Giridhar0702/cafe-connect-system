"""FastAPI routers for administrator food item management and public customer menu."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
import psycopg

from backend.core.exceptions import (
    FoodItemInUseError,
    FoodItemNotFoundError,
    InvalidCategoryReferenceError,
)
from backend.modules.auth.router import (
    NO_STORE_HEADERS,
    require_admin,
    require_csrf_protection,
)
from backend.modules.menu import service
from backend.modules.menu.schemas import (
    AdminFoodItemListResponse,
    AdminFoodItemResponse,
    FoodItemAvailabilityUpdateRequest,
    FoodItemCreateRequest,
    FoodItemUpdateRequest,
    PublicMenuResponse,
)

logger = logging.getLogger(__name__)

admin_router = APIRouter(
    prefix="/api/v1/admin/food-items",
    tags=["Admin Food Items"],
)

public_router = APIRouter(
    prefix="/api/v1/menu",
    tags=["Public Menu"],
)


@admin_router.get(
    "",
    response_model=AdminFoodItemListResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin)],
)
def list_admin_food_items(response: Response) -> AdminFoodItemListResponse:
    """Retrieve all food items including inactive and unassigned legacy items."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.get_admin_food_items()
    except psycopg.Error as exc:
        logger.error(
            "Database error while listing admin food items (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.get(
    "/{food_item_id}",
    response_model=AdminFoodItemResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin)],
)
def get_admin_food_item(
    food_item_id: UUID,
    response: Response,
) -> AdminFoodItemResponse:
    """Retrieve a single food item by ID."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.get_admin_food_item(food_item_id)
    except FoodItemNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while retrieving food item (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.post(
    "",
    response_model=AdminFoodItemResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def create_admin_food_item(
    payload: FoodItemCreateRequest,
    response: Response,
) -> AdminFoodItemResponse:
    """Create a new food item assigned to an existing category."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.create_food_item(payload)
    except InvalidCategoryReferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while creating food item (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.patch(
    "/{food_item_id}/availability",
    response_model=AdminFoodItemResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def update_admin_food_item_availability(
    food_item_id: UUID,
    payload: FoodItemAvailabilityUpdateRequest,
    response: Response,
) -> AdminFoodItemResponse:
    """Toggle a food item's active availability."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.update_food_item_availability(food_item_id, payload)
    except FoodItemNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while updating food item availability (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.patch(
    "/{food_item_id}",
    response_model=AdminFoodItemResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def update_admin_food_item(
    food_item_id: UUID,
    payload: FoodItemUpdateRequest,
    response: Response,
) -> AdminFoodItemResponse:
    """Update one or more fields of an existing food item."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return service.update_food_item(food_item_id, payload)
    except FoodItemNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except InvalidCategoryReferenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while updating food item (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc


@admin_router.delete(
    "/{food_item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin), Depends(require_csrf_protection)],
)
def delete_admin_food_item(food_item_id: UUID) -> Response:
    """Safely delete an unreferenced food item."""
    try:
        service.delete_food_item(food_item_id)
    except FoodItemNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except FoodItemInUseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
            headers=NO_STORE_HEADERS,
        ) from exc
    except psycopg.Error as exc:
        logger.error(
            "Database error while deleting food item (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
            headers=NO_STORE_HEADERS,
        ) from exc

    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers=NO_STORE_HEADERS,
    )


@public_router.get(
    "",
    response_model=PublicMenuResponse,
    status_code=status.HTTP_200_OK,
)
def get_public_menu() -> PublicMenuResponse:
    """Retrieve all categories and their active food items for the customer menu."""
    try:
        return service.get_public_menu()
    except psycopg.Error as exc:
        logger.error(
            "Database error while loading public menu (%s).",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Menu service temporarily unavailable",
        ) from exc
