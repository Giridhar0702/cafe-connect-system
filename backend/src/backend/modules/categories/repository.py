"""Raw SQL repository operations for public.food_categories and dish counts."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import psycopg

from backend.core.exceptions import (
    CategoryInUseError,
    CategoryNotFoundError,
    DuplicateCategoryNameError,
    InvalidCategoryReorderError,
)
from backend.db.connection import get_db_connection

# Transaction-scoped PostgreSQL advisory lock namespace for serializing
# category creation, deletion, and display-order updates without blocking reads.
CATEGORY_ORDER_LOCK_NAME = "public.food_categories:order"

_ADMIN_LIST_QUERY = """
    SELECT
        c.id,
        c.name,
        c.display_order,
        COUNT(f.id)::INTEGER AS food_count,
        c.created_at,
        c.updated_at
    FROM public.food_categories AS c
    LEFT JOIN public.food_items AS f
        ON f.category_id = c.id
    GROUP BY c.id, c.name, c.display_order, c.created_at, c.updated_at
    ORDER BY c.display_order ASC, c.created_at ASC, c.id ASC
"""

_PUBLIC_LIST_QUERY = """
    SELECT
        c.id,
        c.name,
        c.display_order,
        COUNT(f.id)::INTEGER AS food_count
    FROM public.food_categories AS c
    LEFT JOIN public.food_items AS f
        ON f.category_id = c.id
       AND f.is_active = TRUE
    GROUP BY c.id, c.name, c.display_order, c.created_at
    ORDER BY c.display_order ASC, c.created_at ASC, c.id ASC
"""


@dataclass(frozen=True)
class AdminCategoryRecord:
    """Database projection for administrator category responses."""

    id: UUID
    name: str
    display_order: int
    food_count: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PublicCategoryRecord:
    """Database projection for customer-facing category responses."""

    id: UUID
    name: str
    display_order: int
    food_count: int


def _row_to_admin_category(row: tuple) -> AdminCategoryRecord:
    return AdminCategoryRecord(
        id=row[0],
        name=row[1],
        display_order=row[2],
        food_count=row[3],
        created_at=row[4],
        updated_at=row[5],
    )


def _acquire_category_order_lock(cursor: psycopg.Cursor) -> None:
    """Serialize category ordering mutations for the lifetime of the transaction."""
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (CATEGORY_ORDER_LOCK_NAME,),
    )


def list_admin_categories() -> list[AdminCategoryRecord]:
    """Retrieve all categories with total associated food item counts."""
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(_ADMIN_LIST_QUERY)
            rows = cursor.fetchall()

    return [_row_to_admin_category(row) for row in rows]


def list_public_categories() -> list[PublicCategoryRecord]:
    """Retrieve all categories ordered by display_order with active food counts."""
    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(_PUBLIC_LIST_QUERY)
            rows = cursor.fetchall()

    return [
        PublicCategoryRecord(
            id=row[0],
            name=row[1],
            display_order=row[2],
            food_count=row[3],
        )
        for row in rows
    ]


def create_category(*, name: str) -> AdminCategoryRecord:
    """Create a category with the next display_order inside a serialized transaction."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                _acquire_category_order_lock(cursor)

                cursor.execute(
                    """
                    SELECT 1
                    FROM public.food_categories
                    WHERE lower(name) = lower(%s)
                    LIMIT 1
                    """,
                    (name,),
                )
                if cursor.fetchone() is not None:
                    raise DuplicateCategoryNameError()

                cursor.execute(
                    """
                    SELECT COALESCE(MAX(display_order), 0) + 1
                    FROM public.food_categories
                    """
                )
                next_order_row = cursor.fetchone()
                next_display_order = next_order_row[0] if next_order_row else 1

                cursor.execute(
                    """
                    INSERT INTO public.food_categories (name, display_order)
                    VALUES (%s, %s)
                    RETURNING id, name, display_order, created_at, updated_at
                    """,
                    (name, next_display_order),
                )
                row = cursor.fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise DuplicateCategoryNameError() from exc

    if row is None:
        raise RuntimeError("Failed to retrieve newly created category record.")

    return AdminCategoryRecord(
        id=row[0],
        name=row[1],
        display_order=row[2],
        food_count=0,
        created_at=row[3],
        updated_at=row[4],
    )


def update_category(*, category_id: UUID, name: str) -> AdminCategoryRecord:
    """Update a category name while preserving ID, display_order, and food items."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE public.food_categories
                    SET name = %s, updated_at = NOW()
                    WHERE id = %s
                    RETURNING id, name, display_order, created_at, updated_at
                    """,
                    (name, category_id),
                )
                row = cursor.fetchone()
                if row is None:
                    raise CategoryNotFoundError()

                cursor.execute(
                    """
                    SELECT COUNT(id)::INTEGER
                    FROM public.food_items
                    WHERE category_id = %s
                    """,
                    (category_id,),
                )
                count_row = cursor.fetchone()
                food_count = count_row[0] if count_row else 0
    except psycopg.errors.UniqueViolation as exc:
        raise DuplicateCategoryNameError() from exc

    return AdminCategoryRecord(
        id=row[0],
        name=row[1],
        display_order=row[2],
        food_count=food_count,
        created_at=row[3],
        updated_at=row[4],
    )


def delete_category(category_id: UUID) -> None:
    """Delete an unreferenced category safely and compact remaining display orders."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                _acquire_category_order_lock(cursor)

                cursor.execute(
                    """
                    SELECT display_order
                    FROM public.food_categories
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (category_id,),
                )
                existing_row = cursor.fetchone()
                if existing_row is None:
                    raise CategoryNotFoundError()

                deleted_display_order = existing_row[0]

                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM public.food_items
                        WHERE category_id = %s
                    )
                    """,
                    (category_id,),
                )
                in_use_row = cursor.fetchone()
                if in_use_row and in_use_row[0]:
                    raise CategoryInUseError()

                cursor.execute(
                    """
                    DELETE FROM public.food_categories
                    WHERE id = %s
                    """,
                    (category_id,),
                )

                # Keep display_order contiguous (1..N); uq_food_categories_display_order
                # is DEFERRABLE INITIALLY DEFERRED so this single update commits cleanly.
                cursor.execute(
                    """
                    UPDATE public.food_categories
                    SET display_order = display_order - 1
                    WHERE display_order > %s
                    """,
                    (deleted_display_order,),
                )
    except psycopg.errors.ForeignKeyViolation as exc:
        raise CategoryInUseError() from exc


def reorder_categories(category_ids: list[UUID]) -> list[AdminCategoryRecord]:
    """Atomically update all category display_order values inside one transaction."""
    if len(set(category_ids)) != len(category_ids):
        raise InvalidCategoryReorderError(
            "Category reorder request must not contain duplicate category IDs."
        )

    with get_db_connection() as conn:
        with conn.cursor() as cursor:
            _acquire_category_order_lock(cursor)

            cursor.execute(
                """
                SELECT id
                FROM public.food_categories
                ORDER BY display_order ASC, created_at ASC, id ASC
                FOR UPDATE
                """
            )
            existing_rows = cursor.fetchall()
            existing_ids = {row[0] for row in existing_rows}
            requested_ids = set(category_ids)

            if requested_ids != existing_ids:
                raise InvalidCategoryReorderError(
                    "Category reorder request must include every existing category ID exactly once."
                )

            if not category_ids:
                return []

            new_positions = list(range(1, len(category_ids) + 1))

            # Single atomic update; DEFERRABLE INITIALLY DEFERRED unique constraint
            # validates uniqueness across all updated rows at transaction commit.
            cursor.execute(
                """
                UPDATE public.food_categories AS c
                SET display_order = v.new_order,
                    updated_at = NOW()
                FROM unnest(%s::uuid[], %s::integer[]) AS v(id, new_order)
                WHERE c.id = v.id
                """,
                (category_ids, new_positions),
            )

            cursor.execute(_ADMIN_LIST_QUERY)
            updated_rows = cursor.fetchall()

    return [_row_to_admin_category(row) for row in updated_rows]
