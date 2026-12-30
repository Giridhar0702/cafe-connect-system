"""Business logic for administrator food item management and public menu."""

from uuid import UUID

from backend.modules.menu import repository
from backend.modules.menu.schemas import (
    AdminFoodItemListResponse,
    AdminFoodItemResponse,
    FoodItemAvailabilityUpdateRequest,
    FoodItemCreateRequest,
    FoodItemUpdateRequest,
    PublicMenuCategoryResponse,
    PublicMenuFoodItemResponse,
    PublicMenuResponse,
)


def _to_admin_response(
    record: repository.AdminFoodItemRecord,
) -> AdminFoodItemResponse:
    return AdminFoodItemResponse(
        id=record.id,
        name=record.name,
        category_id=record.category_id,
        category_name=record.category_name,
        food_type=record.food_type,  # type: ignore[arg-type]
        price=record.price,
        description=record.description,
        image_url=record.image_url,
        is_active=record.is_active,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def get_admin_food_items() -> AdminFoodItemListResponse:
    """Return all food items (including inactive and unassigned legacy items)."""
    records = repository.list_admin_food_items()
    items = [_to_admin_response(record) for record in records]
    return AdminFoodItemListResponse(items=items, total=len(items))


def get_admin_food_item(food_item_id: UUID) -> AdminFoodItemResponse:
    """Return a single food item by ID."""
    record = repository.get_admin_food_item_by_id(food_item_id)
    return _to_admin_response(record)


def create_food_item(
    payload: FoodItemCreateRequest,
) -> AdminFoodItemResponse:
    """Create a new food item linked to a validated category."""
    record = repository.create_food_item(
        name=payload.name,
        category_id=payload.category_id,
        food_type=payload.food_type,
        price=payload.price,
        description=payload.description,
        image_url=payload.image_url,
        is_active=payload.is_active,
    )
    return _to_admin_response(record)


def update_food_item(
    food_item_id: UUID,
    payload: FoodItemUpdateRequest,
) -> AdminFoodItemResponse:
    """Partially update an existing food item preserving omitted fields."""
    updates = {
        field_name: getattr(payload, field_name)
        for field_name in payload.model_fields_set
    }
    record = repository.update_food_item(food_item_id, updates)
    return _to_admin_response(record)


def update_food_item_availability(
    food_item_id: UUID,
    payload: FoodItemAvailabilityUpdateRequest,
) -> AdminFoodItemResponse:
    """Toggle a food item's active availability flag."""
    record = repository.update_food_item_availability(
        food_item_id,
        is_active=payload.is_active,
    )
    return _to_admin_response(record)


def delete_food_item(food_item_id: UUID) -> None:
    """Safely delete an unreferenced food item."""
    repository.delete_food_item(food_item_id)


def get_public_menu() -> PublicMenuResponse:
    """Return all categories and their active food items grouped by category ID."""
    records = repository.get_public_menu()
    categories = [
        PublicMenuCategoryResponse(
            id=cat.id,
            name=cat.name,
            display_order=cat.display_order,
            food_count=len(cat.items),
            items=[
                PublicMenuFoodItemResponse(
                    id=item.id,
                    name=item.name,
                    food_type=item.food_type,  # type: ignore[arg-type]
                    price=item.price,
                    description=item.description,
                    image_url=item.image_url,
                )
                for item in cat.items
            ],
        )
        for cat in records
    ]
    return PublicMenuResponse(categories=categories)
