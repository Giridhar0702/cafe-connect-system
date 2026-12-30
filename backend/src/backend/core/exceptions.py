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
