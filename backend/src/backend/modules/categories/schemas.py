"""Pydantic request and response schemas for food category management."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

MAX_CATEGORY_NAME_LENGTH = 100


def _normalize_and_validate_category_name(value: Any) -> str:
    """Trim whitespace and enforce public.food_categories.name rules."""
    if not isinstance(value, str):
        raise ValueError("Category name must be a valid string.")

    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Category name must not be empty.")
    if len(trimmed) > MAX_CATEGORY_NAME_LENGTH:
        raise ValueError(
            f"Category name must be at most {MAX_CATEGORY_NAME_LENGTH} characters."
        )
    if any(ord(ch) < 32 for ch in trimmed):
        raise ValueError("Category name contains invalid control characters.")
    return trimmed


class CategoryCreateRequest(BaseModel):
    """Request payload for creating a food category."""

    model_config = ConfigDict(extra="forbid")

    name: str

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        return _normalize_and_validate_category_name(value)


class CategoryUpdateRequest(BaseModel):
    """Request payload for updating a food category."""

    model_config = ConfigDict(extra="forbid")

    name: str

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        return _normalize_and_validate_category_name(value)


class CategoryReorderRequest(BaseModel):
    """Request payload for persisting a complete category display order."""

    model_config = ConfigDict(extra="forbid")

    category_ids: list[UUID]

    @field_validator("category_ids", mode="after")
    @classmethod
    def _validate_unique_ids(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("Category IDs must not contain duplicates.")
        return value


class AdminCategoryResponse(BaseModel):
    """Administrator view of a food category with total associated dish count."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    display_order: int
    food_count: int
    created_at: datetime
    updated_at: datetime


class AdminCategoryListResponse(BaseModel):
    """Response payload for listing administrator categories."""

    model_config = ConfigDict(extra="forbid")

    categories: list[AdminCategoryResponse]
    total: int


class PublicCategoryResponse(BaseModel):
    """Customer-facing category representation with active food dish count."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    display_order: int
    food_count: int


class PublicCategoryListResponse(BaseModel):
    """Response payload for listing customer-visible categories."""

    model_config = ConfigDict(extra="forbid")

    categories: list[PublicCategoryResponse]
