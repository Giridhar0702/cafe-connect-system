"""Raw SQL repository operations for public.food_items and public customer menu."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg

from backend.core.exceptions import (
    FoodItemInUseError,
    FoodItemNotFoundError,
    InvalidCategoryReferenceError,
)
from backend.db.connection import get_db_connection

_ADMIN_FOOD_SELECT = """
    SELECT
        f.id,
        f.name,
        f.category_id,
        COALESCE(c.name, 'Unassigned') AS category_name,
        f.food_type,
        f.price,
        f.description,
        f.image_url,
        f.is_active,
        f.created_at,
        f.updated_at
    FROM public.food_items AS f
    LEFT JOIN public.food_categories AS c
        ON c.id = f.category_id
"""

_ADMIN_FOOD_LIST_QUERY = (
    _ADMIN_FOOD_SELECT
    + " ORDER BY c.display_order ASC NULLS LAST, f.created_at ASC, f.id ASC"
)

_ADMIN_FOOD_BY_ID_QUERY = _ADMIN_FOOD_SELECT + " WHERE f.id = %s LIMIT 1"

_PUBLIC_MENU_QUERY = """
    SELECT
        c.id,
        c.name,
        c.display_order,
        f.id,
        f.name,
        f.food_type,
        f.price,
        f.description,
        f.image_url
    FROM public.food_categories AS c
    LEFT JOIN public.food_items AS f
        ON f.category_id = c.id
       AND f.is_active = TRUE
    ORDER BY
        c.display_order ASC, c.created_at ASC, c.id ASC,
        f.created_at ASC, f.id ASC
"""

# Explicit allowlist of updatable column names for safe dynamic PATCH queries.
_ALLOWED_UPDATE_COLUMNS = frozenset(
    {
        "name",
        "category_id",
        "food_type",
        "price",
        "description",
        "image_url",
        "is_active",
    }
)


@dataclass(frozen=True)
class AdminFoodItemRecord:
    """Database projection for administrator food item views."""

    id: UUID
    name: str
    category_id: UUID | None
    category_name: str
    food_type: str
    price: Decimal
    description: str | None
    image_url: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PublicMenuFoodItemRecord:
    """Database projection for active customer-visible menu items."""

    id: UUID
    name: str
    food_type: str
    price: Decimal
    description: str | None
    image_url: str | None


@dataclass(frozen=True)
class PublicMenuCategoryRecord:
    """Database projection for a category and its ordered active menu items."""

    id: UUID
    name: str
    display_order: int
    items: list[PublicMenuFoodItemRecord]


def _row_to_admin_food_item(row: tuple) -> AdminFoodItemRecord:
    return AdminFoodItemRecord(
        id=row[0],
        name=row[1],
        category_id=row[2],
        category_name=row[3],
        food_type=row[4],
        price=row[5],
        description=row[6],
        image_url=row[7],
        is_active=row[8],
        created_at=row[9],
        updated_at=row[10],
    )


def _ensure_category_exists(cursor: psycopg.Cursor, category_id: UUID) -> str:
    """Verify the referenced category exists and return its name."""
    cursor.execute(
        """
        SELECT name
        FROM public.food_categories
        WHERE id = %s
        """,
        (category_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise InvalidCategoryReferenceError()
    return row[0]


def list_admin_food_items() -> list[AdminFoodItemRecord]:
    """Retrieve all food items (active, inactive, and legacy unassigned)."""
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(_ADMIN_FOOD_LIST_QUERY)
            rows = cursor.fetchall()

    return [_row_to_admin_food_item(row) for row in rows]


def get_admin_food_item_by_id(food_item_id: UUID) -> AdminFoodItemRecord:
    """Retrieve a single food item by UUID or raise FoodItemNotFoundError."""
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(_ADMIN_FOOD_BY_ID_QUERY, (food_item_id,))
            row = cursor.fetchone()

    if row is None:
        raise FoodItemNotFoundError()
    return _row_to_admin_food_item(row)


def create_food_item(
    *,
    name: str,
    category_id: UUID,
    food_type: str,
    price: Decimal,
    description: str | None,
    image_url: str | None,
    is_active: bool,
) -> AdminFoodItemRecord:
    """Insert a new food item linked to an existing category."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                category_name = _ensure_category_exists(cursor, category_id)
                cursor.execute(
                    """
                    INSERT INTO public.food_items (
                        name,
                        category_id,
                        food_type,
                        price,
                        description,
                        image_url,
                        is_active
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING
                        id,
                        name,
                        category_id,
                        food_type,
                        price,
                        description,
                        image_url,
                        is_active,
                        created_at,
                        updated_at
                    """,
                    (
                        name,
                        category_id,
                        food_type,
                        price,
                        description,
                        image_url,
                        is_active,
                    ),
                )
                row = cursor.fetchone()
    except psycopg.errors.ForeignKeyViolation as exc:
        raise InvalidCategoryReferenceError() from exc

    if row is None:
        raise RuntimeError("Failed to retrieve newly created food item record.")

    return AdminFoodItemRecord(
        id=row[0],
        name=row[1],
        category_id=row[2],
        category_name=category_name,
        food_type=row[3],
        price=row[4],
        description=row[5],
        image_url=row[6],
        is_active=row[7],
        created_at=row[8],
        updated_at=row[9],
    )


def update_food_item(
    food_item_id: UUID,
    updates: dict[str, Any],
) -> AdminFoodItemRecord:
    """Partially update a food item using an explicit allowlist of columns."""
    filtered_updates = {
        key: value
        for key, value in updates.items()
        if key in _ALLOWED_UPDATE_COLUMNS
    }
    if not filtered_updates:
        raise ValueError("No valid fields provided for food item update.")

    set_clauses = [f"{col} = %s" for col in filtered_updates]
    set_clauses.append("updated_at = NOW()")
    params: list[Any] = list(filtered_updates.values())
    params.append(food_item_id)

    update_sql = (
        f"UPDATE public.food_items SET {', '.join(set_clauses)} "
        "WHERE id = %s RETURNING id"
    )

    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                if "category_id" in filtered_updates:
                    _ensure_category_exists(cursor, filtered_updates["category_id"])

                cursor.execute(update_sql, tuple(params))
                updated_row = cursor.fetchone()
                if updated_row is None:
                    raise FoodItemNotFoundError()

                cursor.execute(_ADMIN_FOOD_BY_ID_QUERY, (food_item_id,))
                joined_row = cursor.fetchone()
    except psycopg.errors.ForeignKeyViolation as exc:
        raise InvalidCategoryReferenceError() from exc

    if joined_row is None:
        raise FoodItemNotFoundError()
    return _row_to_admin_food_item(joined_row)


def update_food_item_availability(
    food_item_id: UUID,
    *,
    is_active: bool,
) -> AdminFoodItemRecord:
    """Update only the availability status of a food item."""
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.food_items
                SET is_active = %s,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING id
                """,
                (is_active, food_item_id),
            )
            updated_row = cursor.fetchone()
            if updated_row is None:
                raise FoodItemNotFoundError()

            cursor.execute(_ADMIN_FOOD_BY_ID_QUERY, (food_item_id,))
            joined_row = cursor.fetchone()

    if joined_row is None:
        raise FoodItemNotFoundError()
    return _row_to_admin_food_item(joined_row)


def delete_food_item(food_item_id: UUID) -> None:
    """Delete a food item if no historical sales or reservation records reference it."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id
                    FROM public.food_items
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (food_item_id,),
                )
                if cursor.fetchone() is None:
                    raise FoodItemNotFoundError()

                # Guard historical stock/sales records because food_daily_stock and
                # food_stock_reservations currently use ON DELETE CASCADE.
                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM public.food_daily_stock AS ds
                        WHERE ds.food_item_id = %s
                          AND (
                              ds.quantity_sold > 0
                              OR EXISTS (
                                  SELECT 1
                                  FROM public.food_stock_reservations AS r
                                  WHERE r.daily_stock_id = ds.id
                              )
                          )
                    )
                    """,
                    (food_item_id,),
                )
                in_use_row = cursor.fetchone()
                if in_use_row and in_use_row[0]:
                    raise FoodItemInUseError()

                cursor.execute(
                    """
                    DELETE FROM public.food_items
                    WHERE id = %s
                    """,
                    (food_item_id,),
                )
    except psycopg.errors.ForeignKeyViolation as exc:
        raise FoodItemInUseError() from exc


def get_public_menu() -> list[PublicMenuCategoryRecord]:
    """Retrieve all categories with their active food items in a single LEFT JOIN."""
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(_PUBLIC_MENU_QUERY)
            rows = cursor.fetchall()

    categories_by_id: dict[UUID, PublicMenuCategoryRecord] = {}
    ordered_categories: list[PublicMenuCategoryRecord] = []

    for row in rows:
        cat_id = row[0]
        cat_name = row[1]
        display_order = row[2]
        food_id = row[3]

        category = categories_by_id.get(cat_id)
        if category is None:
            category = PublicMenuCategoryRecord(
                id=cat_id,
                name=cat_name,
                display_order=display_order,
                items=[],
            )
            categories_by_id[cat_id] = category
            ordered_categories.append(category)

        if food_id is not None:
            category.items.append(
                PublicMenuFoodItemRecord(
                    id=food_id,
                    name=row[4],
                    food_type=row[5],
                    price=row[6],
                    description=row[7],
                    image_url=row[8],
                )
            )

    return ordered_categories
