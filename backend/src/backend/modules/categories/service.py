"""Business logic for administrator and public food category operations."""

from uuid import UUID

from backend.core.exceptions import InvalidCategoryReorderError
from backend.modules.categories import repository
from backend.modules.categories.schemas import (
    AdminCategoryListResponse,
    AdminCategoryResponse,
    CategoryCreateRequest,
    CategoryReorderRequest,
    CategoryUpdateRequest,
    PublicCategoryListResponse,
    PublicCategoryResponse,
)


def _to_admin_response(
    record: repository.AdminCategoryRecord,
) -> AdminCategoryResponse:
    return AdminCategoryResponse(
        id=record.id,
        name=record.name,
        display_order=record.display_order,
        food_count=record.food_count,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def get_admin_categories() -> AdminCategoryListResponse:
    """Return all categories ordered by display_order with total dish counts."""
    records = repository.list_admin_categories()
    categories = [_to_admin_response(record) for record in records]
    return AdminCategoryListResponse(
        categories=categories,
        total=len(categories),
    )


def get_public_categories() -> PublicCategoryListResponse:
    """Return all customer-facing categories with active food dish counts."""
    records = repository.list_public_categories()
    categories = [
        PublicCategoryResponse(
            id=record.id,
            name=record.name,
            display_order=record.display_order,
            food_count=record.food_count,
        )
        for record in records
    ]
    return PublicCategoryListResponse(categories=categories)


def create_category(payload: CategoryCreateRequest) -> AdminCategoryResponse:
    """Create a new category with the next display_order position."""
    record = repository.create_category(name=payload.name)
    return _to_admin_response(record)


def update_category(
    category_id: UUID,
    payload: CategoryUpdateRequest,
) -> AdminCategoryResponse:
    """Rename an existing category while preserving its ID and food links."""
    record = repository.update_category(
        category_id=category_id,
        name=payload.name,
    )
    return _to_admin_response(record)


def delete_category(category_id: UUID) -> None:
    """Safely delete an unreferenced category."""
    repository.delete_category(category_id)


def reorder_categories(
    payload: CategoryReorderRequest,
) -> AdminCategoryListResponse:
    """Validate and persist a full category display order."""
    if len(set(payload.category_ids)) != len(payload.category_ids):
        raise InvalidCategoryReorderError(
            "Category reorder request must not contain duplicate category IDs."
        )

    records = repository.reorder_categories(payload.category_ids)
    categories = [_to_admin_response(record) for record in records]
    return AdminCategoryListResponse(
        categories=categories,
        total=len(categories),
    )
