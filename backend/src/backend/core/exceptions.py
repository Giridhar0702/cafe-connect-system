"""Domain exceptions for backend authentication and request validation."""

GENERIC_LOGIN_ERROR_MESSAGE = "Invalid username or password"


class InvalidCredentialsError(Exception):
    """Raised when administrator login credentials fail or account is disabled."""

    def __init__(self, message: str = GENERIC_LOGIN_ERROR_MESSAGE) -> None:
        super().__init__(message)


class UnauthenticatedAdminError(Exception):
    """Raised when an administrator session cookie is missing, expired, revoked, or invalid."""

    def __init__(self, message: str = "Authentication required") -> None:
        super().__init__(message)


class UntrustedOriginError(Exception):
    """Raised when a browser login request originates from an untrusted origin."""

    def __init__(self, message: str = "Untrusted request origin") -> None:
        super().__init__(message)


class RateLimitExceededError(Exception):
    """Raised when repeated login attempts exceed the allowed rate limit."""

    def __init__(
        self,
        retry_after_seconds: int,
        message: str = "Too many login attempts. Please try again later.",
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, retry_after_seconds)


class DuplicateAdminUsernameError(Exception):
    """Raised when creating an administrator with an existing username."""

    def __init__(
        self, message: str = "An administrator with this username already exists."
    ) -> None:
        super().__init__(message)


class CategoryNotFoundError(Exception):
    """Raised when a requested food category does not exist."""

    def __init__(self, message: str = "Category not found.") -> None:
        super().__init__(message)


class DuplicateCategoryNameError(Exception):
    """Raised when creating or renaming a category to an existing name."""

    def __init__(
        self, message: str = "A category with this name already exists."
    ) -> None:
        super().__init__(message)


class CategoryInUseError(Exception):
    """Raised when attempting to delete a category referenced by food items."""

    def __init__(
        self,
        message: str = "Cannot delete category because food items are still assigned to it.",
    ) -> None:
        super().__init__(message)


class InvalidCategoryReorderError(Exception):
    """Raised when a category reorder payload has missing, duplicate, or unknown IDs."""

    def __init__(
        self,
        message: str = "Category reorder request must include every existing category ID exactly once.",
    ) -> None:
        super().__init__(message)


class FoodItemNotFoundError(Exception):
    """Raised when a requested food item does not exist."""

    def __init__(self, message: str = "Food item not found.") -> None:
        super().__init__(message)


class FoodItemInUseError(Exception):
    """Raised when attempting to delete a food item referenced by existing records."""

    def __init__(
        self,
        message: str = (
            "Cannot delete food item because it is referenced by existing records. "
            "Deactivate the item instead."
        ),
    ) -> None:
        super().__init__(message)


class InvalidCategoryReferenceError(Exception):
    """Raised when a food item references a nonexistent category ID."""

    def __init__(
        self, message: str = "Selected category does not exist."
    ) -> None:
        super().__init__(message)


class InvalidMobileNumberError(Exception):
    """Raised when a mobile number does not match a valid Indian mobile format."""

    def __init__(
        self,
        message: str = "Please enter a valid 10-digit Indian mobile number.",
    ) -> None:
        super().__init__(message)


class UnauthenticatedCustomerError(Exception):
    """Raised when a customer session cookie is missing, expired, revoked, or invalid."""

    def __init__(self, message: str = "Authentication required") -> None:
        super().__init__(message)


class IncompleteCustomerProfileError(Exception):
    """Raised when an action requires a completed customer profile."""

    def __init__(
        self, message: str = "Customer profile completion required"
    ) -> None:
        super().__init__(message)


class CustomerAccountDisabledError(Exception):
    """Raised when a verified customer account is inactive/disabled."""

    def __init__(self, message: str = "Authentication failed") -> None:
        super().__init__(message)


class ProfileAlreadyCompletedError(Exception):
    """Raised when the onboarding completion endpoint is called for a completed profile."""

    def __init__(
        self, message: str = "Customer profile is already completed."
    ) -> None:
        super().__init__(message)


class OtpCooldownError(Exception):
    """Raised when a customer requests another OTP before the resend cooldown elapses."""

    def __init__(
        self,
        retry_after_seconds: int,
        message: str = "Please wait before requesting another OTP.",
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, retry_after_seconds)


class OtpRateLimitExceededError(Exception):
    """Raised when OTP requests exceed configured rate limits."""

    def __init__(
        self,
        retry_after_seconds: int,
        message: str = "Too many OTP requests. Please try again later.",
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, retry_after_seconds)


class OtpChallengeNotFoundError(Exception):
    """Raised when a referenced OTP challenge does not exist."""

    def __init__(self, message: str = "OTP challenge not found.") -> None:
        super().__init__(message)


class OtpChallengeInvalidError(Exception):
    """Raised when an OTP challenge is expired, consumed, invalidated, or unusable."""

    def __init__(
        self,
        message: str = "Invalid or expired OTP challenge. Please request a new OTP.",
    ) -> None:
        super().__init__(message)


class OtpMaxAttemptsExceededError(Exception):
    """Raised when an OTP challenge reaches the maximum allowed verification attempts."""

    def __init__(
        self,
        message: str = "Maximum OTP verification attempts exceeded. Please request a new OTP.",
    ) -> None:
        super().__init__(message)


class OtpVerificationFailedError(Exception):
    """Raised when the submitted OTP code is rejected by the provider."""

    def __init__(
        self, message: str = "Invalid or expired OTP code."
    ) -> None:
        super().__init__(message)


class OtpProviderError(Exception):
    """Raised when the MiniMoth OTP provider fails, times out, or returns invalid data."""

    def __init__(
        self,
        message: str = "OTP service is temporarily unavailable.",
        *,
        status_code: int = 503,
        retry_after_seconds: int | None = None,
        is_ambiguous: bool = False,
        is_rate_limited: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = (
            max(1, retry_after_seconds) if retry_after_seconds is not None else None
        )
        self.is_ambiguous = is_ambiguous
        self.is_rate_limited = is_rate_limited
