"""Pydantic request and response schemas for food item management and public menu."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    field_serializer,
    field_validator,
    model_validator,
)

MAX_FOOD_NAME_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 2000
MAX_IMAGE_URL_LENGTH = 2048
MAX_PRICE = Decimal("99999999.99")
PRICE_QUANTIZER = Decimal("0.01")

FoodType = Literal["veg", "non_veg", "egg"]

_REQUIRED_PATCH_FIELDS = frozenset(
    {"name", "category_id", "food_type", "price", "is_active"}
)


def _validate_food_name(value: Any) -> str:
    """Trim whitespace and enforce public.food_items.name constraints."""
    if not isinstance(value, str):
        raise ValueError("Food name must be a valid string.")

    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Food name must not be empty.")
    if len(trimmed) > MAX_FOOD_NAME_LENGTH:
        raise ValueError(
            f"Food name must be at most {MAX_FOOD_NAME_LENGTH} characters."
        )
    if any(ord(ch) < 32 for ch in trimmed):
        raise ValueError("Food name contains invalid control characters.")
    return trimmed


def _validate_price(value: Any) -> Decimal:
    """Validate non-negative NUMERIC(10, 2) monetary values using Decimal."""
    if isinstance(value, bool):
        raise ValueError("Price must be a valid decimal number.")

    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, (int, float, str)):
        raw = str(value).strip()
        if not raw:
            raise ValueError("Price must not be empty.")
        try:
            dec = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError("Price must be a valid decimal number.") from exc
    else:
        raise ValueError("Price must be a valid decimal number.")

    if not dec.is_finite():
        raise ValueError("Price must be a finite number.")
    if dec < Decimal("0"):
        raise ValueError("Price must be zero or greater.")
    if dec > MAX_PRICE:
        raise ValueError(f"Price must not exceed {MAX_PRICE}.")

    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("Price must have at most 2 decimal places.")

    return dec.quantize(PRICE_QUANTIZER)


def _validate_description(value: Any) -> str | None:
    """Normalize optional food descriptions."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Description must be a valid string.")
    if "\x00" in value:
        raise ValueError("Description contains invalid characters.")

    trimmed = value.strip()
    if not trimmed:
        return None
    if len(trimmed) > MAX_DESCRIPTION_LENGTH:
        raise ValueError(
            f"Description must be at most {MAX_DESCRIPTION_LENGTH} characters."
        )
    return trimmed


def _validate_image_url(value: Any) -> str | None:
    """Validate optional HTTP/HTTPS image URLs without fetching them."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Image URL must be a valid string.")

    trimmed = value.strip()
    if not trimmed:
        return None
    if len(trimmed) > MAX_IMAGE_URL_LENGTH:
        raise ValueError(
            f"Image URL must be at most {MAX_IMAGE_URL_LENGTH} characters."
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in trimmed):
        raise ValueError("Image URL must not contain whitespace or control characters.")

    parsed = urlsplit(trimmed)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Image URL must be a valid http:// or https:// URL.")
    return trimmed


class FoodItemCreateRequest(BaseModel):
    """Request payload for creating a food item."""

    model_config = ConfigDict(extra="forbid")

    name: str
    category_id: UUID
    food_type: FoodType
    price: Decimal
    description: str | None = None
    image_url: str | None = None
    is_active: bool = True

    @field_validator("name", mode="before")
    @classmethod
    def _check_name(cls, value: Any) -> str:
        return _validate_food_name(value)

    @field_validator("price", mode="before")
    @classmethod
    def _check_price(cls, value: Any) -> Decimal:
        return _validate_price(value)

    @field_validator("description", mode="before")
    @classmethod
    def _check_description(cls, value: Any) -> str | None:
        return _validate_description(value)

    @field_validator("image_url", mode="before")
    @classmethod
    def _check_image_url(cls, value: Any) -> str | None:
        return _validate_image_url(value)

    @field_validator("is_active", mode="before")
    @classmethod
    def _check_is_active(cls, value: Any) -> bool:
        if not isinstance(value, bool):
            raise ValueError("is_active must be a boolean.")
        return value


class FoodItemUpdateRequest(BaseModel):
    """Partial update payload for editing a food item."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    category_id: UUID | None = None
    food_type: FoodType | None = None
    price: Decimal | None = None
    description: str | None = None
    image_url: str | None = None
    is_active: bool | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _check_name(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _validate_food_name(value)

    @field_validator("price", mode="before")
    @classmethod
    def _check_price(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return _validate_price(value)

    @field_validator("description", mode="before")
    @classmethod
    def _check_description(cls, value: Any) -> str | None:
        return _validate_description(value)

    @field_validator("image_url", mode="before")
    @classmethod
    def _check_image_url(cls, value: Any) -> str | None:
        return _validate_image_url(value)

    @field_validator("is_active", mode="before")
    @classmethod
    def _check_is_active(cls, value: Any) -> bool | None:
        if value is None:
            return None
        if not isinstance(value, bool):
            raise ValueError("is_active must be a boolean.")
        return value

    @model_validator(mode="after")
    def _check_patch_fields(self) -> "FoodItemUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")

        for field_name in _REQUIRED_PATCH_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} must not be null.")
        return self


class FoodItemAvailabilityUpdateRequest(BaseModel):
    """Request payload for toggling food item availability."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool

    @field_validator("is_active", mode="before")
    @classmethod
    def _check_is_active(cls, value: Any) -> bool:
        if not isinstance(value, bool):
            raise ValueError("is_active must be a boolean.")
        return value


class AdminFoodItemResponse(BaseModel):
    """Administrator representation of a food item with category name."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    category_id: UUID | None
    category_name: str
    food_type: FoodType
    price: Decimal
    description: str | None
    image_url: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_serializer("price")
    def _serialize_price(self, value: Decimal) -> str:
        return f"{value:.2f}"


class AdminFoodItemListResponse(BaseModel):
    """Response payload for listing all administrator food items."""

    model_config = ConfigDict(extra="forbid")

    items: list[AdminFoodItemResponse]
    total: int


class PublicMenuFoodItemResponse(BaseModel):
    """Customer-facing food item representation on the public menu."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    food_type: FoodType
    price: Decimal
    description: str | None
    image_url: str | None

    @field_serializer("price")
    def _serialize_price(self, value: Decimal) -> str:
        return f"{value:.2f}"


class PublicMenuCategoryResponse(BaseModel):
    """Customer-facing category with its active food items."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    display_order: int
    food_count: int
    items: list[PublicMenuFoodItemResponse]


class PublicMenuResponse(BaseModel):
    """Response payload for GET /api/v1/menu."""

    model_config = ConfigDict(extra="forbid")

    categories: list[PublicMenuCategoryResponse]
