"""Pydantic schemas and reusable validation helpers for customer authentication."""

from datetime import datetime
import re
from typing import Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    SecretStr,
    field_validator,
    model_validator,
)

NATIONAL_INDIAN_MOBILE_REGEX = re.compile(r"^[6-9][0-9]{9}$")
E164_INDIAN_MOBILE_REGEX = re.compile(r"^\+91[6-9][0-9]{9}$")
OTP_CODE_REGEX = re.compile(r"^[0-9]{6}$")

MAX_CUSTOMER_FULL_NAME_LENGTH = 100


def normalize_indian_mobile_number(value: Any) -> str:
    """Normalize and validate an Indian mobile number string into +91XXXXXXXXXX.

    Strictly rejects non-string inputs (such as integers) so mobile numbers
    are never treated as numeric values.
    """
    if not isinstance(value, str):
        raise ValueError("Mobile number must be a string.")

    candidate = value.strip()
    if NATIONAL_INDIAN_MOBILE_REGEX.match(candidate):
        return f"+91{candidate}"
    if E164_INDIAN_MOBILE_REGEX.match(candidate):
        return candidate

    raise ValueError(
        "Please enter a valid 10-digit Indian mobile number starting with 6-9."
    )


def normalize_customer_full_name(value: Any) -> str:
    """Trim and validate a customer full name against database constraints."""
    if not isinstance(value, str):
        raise ValueError("Full name must be a string.")

    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Full name must not be empty.")
    if len(trimmed) > MAX_CUSTOMER_FULL_NAME_LENGTH:
        raise ValueError(
            f"Full name must be at most {MAX_CUSTOMER_FULL_NAME_LENGTH} characters."
        )
    if any(ord(ch) < 32 for ch in trimmed):
        raise ValueError("Full name contains invalid control characters.")
    return trimmed


class SendOtpRequest(BaseModel):
    """Request body for POST /api/v1/customer/auth/send-otp."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    mobile_number: str

    @field_validator("mobile_number", mode="before")
    @classmethod
    def _validate_and_normalize_mobile(cls, value: Any) -> str:
        return normalize_indian_mobile_number(value)


class SendOtpResponse(BaseModel):
    """Response body for POST /api/v1/customer/auth/send-otp."""

    model_config = ConfigDict(extra="forbid")

    message: str = "OTP requested successfully"
    challenge_id: UUID
    expires_at: datetime
    resend_after_seconds: int


class OtpStatusResponse(BaseModel):
    """Safe delivery status returned by GET /api/v1/customer/auth/otp-status/{id}."""

    model_config = ConfigDict(extra="forbid")

    challenge_id: UUID
    delivery_channel: str | None
    delivery_status: str | None
    delivered_at: datetime | None
    expires_at: datetime


class VerifyOtpRequest(BaseModel):
    """Request body for POST /api/v1/customer/auth/verify-otp.

    The 6-digit OTP code is strictly validated as a string (preserving leading zeros)
    and wrapped in SecretStr so validation errors never echo the submitted code.
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    challenge_id: UUID
    code: SecretStr

    @model_validator(mode="before")
    @classmethod
    def _protect_otp_input(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return None

        sanitized = dict(data)
        if "code" in sanitized:
            raw_code = sanitized["code"]
            if isinstance(raw_code, SecretStr):
                code_str = raw_code.get_secret_value()
                if not OTP_CODE_REGEX.match(code_str):
                    raise ValueError("OTP code must be a 6-digit numeric string.")
            elif isinstance(raw_code, str):
                if not OTP_CODE_REGEX.match(raw_code):
                    raise ValueError("OTP code must be a 6-digit numeric string.")
                sanitized["code"] = SecretStr(raw_code)
            else:
                raise ValueError("OTP code must be a 6-digit numeric string.")
        return sanitized

    @field_validator("code", mode="after")
    @classmethod
    def _validate_otp_code(cls, value: SecretStr) -> SecretStr:
        if not OTP_CODE_REGEX.match(value.get_secret_value()):
            raise ValueError("OTP code must be a 6-digit numeric string.")
        return value


class CustomerSummary(BaseModel):
    """Safe customer summary returned after verification or profile updates."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    mobile_number: str
    full_name: str | None


class VerifyOtpResponse(BaseModel):
    """Response body for POST /api/v1/customer/auth/verify-otp."""

    model_config = ConfigDict(extra="forbid")

    message: str
    profile_completed: bool
    customer: CustomerSummary


class CompleteProfileRequest(BaseModel):
    """Request body for POST /api/v1/customer/auth/complete-profile."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    full_name: str

    @field_validator("full_name", mode="before")
    @classmethod
    def _validate_full_name(cls, value: Any) -> str:
        return normalize_customer_full_name(value)


class UpdateCustomerProfileRequest(BaseModel):
    """Request body for PATCH /api/v1/customer/profile."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    full_name: str

    @field_validator("full_name", mode="before")
    @classmethod
    def _validate_full_name(cls, value: Any) -> str:
        return normalize_customer_full_name(value)


class CustomerProfileResponse(BaseModel):
    """Response body for profile completion and profile update endpoints."""

    model_config = ConfigDict(extra="forbid")

    message: str
    profile_completed: bool
    customer: CustomerSummary


class CustomerProfileDetail(BaseModel):
    """Authenticated customer detail returned by GET /api/v1/customer/auth/me."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    mobile_number: str
    full_name: str | None
    phone_verified: bool
    phone_verified_at: datetime
    profile_completed: bool


class CustomerMeResponse(BaseModel):
    """Response body for GET /api/v1/customer/auth/me."""

    model_config = ConfigDict(extra="forbid")

    customer: CustomerProfileDetail
