"""Application configuration loaded from environment variables."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

# Resolve backend/.env independently of the current working directory.
ENV_FILE_PATH = Path(__file__).resolve().parents[3] / ".env"

VALID_SSL_MODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)

ADMIN_SESSION_COOKIE_NAME = "admin_session"
ADMIN_SESSION_COOKIE_PATH = "/api/v1/admin"
DEFAULT_ADMIN_SESSION_LIFETIME_HOURS = 8
MAX_ADMIN_SESSION_LIFETIME_HOURS = 720
DEFAULT_ADMIN_TRUSTED_ORIGINS = "http://localhost:5173"

VALID_APP_ENVS = frozenset({"development", "production"})
VALID_MINIMOTH_MODES = frozenset({"test", "live"})
MINIMOTH_API_BASE_URL = "https://api.minimoth.dev/v1"
CUSTOMER_SESSION_COOKIE_NAME = "customer_session"
CUSTOMER_SESSION_COOKIE_PATH = "/api/v1"
SANDBOX_OTP_FALLBACK_VALIDITY_MINUTES = 5

DEFAULT_APP_ENV = "development"
DEFAULT_MINIMOTH_MODE = "test"
DEFAULT_MINIMOTH_REQUEST_TIMEOUT = 30
MIN_MINIMOTH_REQUEST_TIMEOUT = 1
MAX_MINIMOTH_REQUEST_TIMEOUT = 120

DEFAULT_CUSTOMER_SESSION_LIFETIME_DAYS = 30
MIN_CUSTOMER_SESSION_LIFETIME_DAYS = 1
MAX_CUSTOMER_SESSION_LIFETIME_DAYS = 365

DEFAULT_CUSTOMER_ONBOARDING_SESSION_MINUTES = 15
MIN_CUSTOMER_ONBOARDING_SESSION_MINUTES = 1
MAX_CUSTOMER_ONBOARDING_SESSION_MINUTES = 120

DEFAULT_CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS = 60
MIN_CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS = 1
MAX_CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS = 3600

DEFAULT_CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS = 5
MIN_CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS = 1
MAX_CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS = 20

DEFAULT_CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES = 3
MIN_CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES = 1
MAX_CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES = 50

load_dotenv(dotenv_path=ENV_FILE_PATH)


@dataclass(frozen=True)
class DatabaseConfig:
    """PostgreSQL connection settings."""

    host: str
    port: int
    name: str
    user: str
    password: str = field(repr=False)
    ssl_mode: str


@dataclass(frozen=True)
class AuthConfig:
    """Administrator session authentication settings."""

    session_lifetime_hours: int
    cookie_secure: bool
    trusted_origins: tuple[str, ...]
    cookie_name: str = ADMIN_SESSION_COOKIE_NAME
    cookie_path: str = ADMIN_SESSION_COOKIE_PATH


@dataclass(frozen=True)
class CustomerAuthConfig:
    """Customer OTP and session authentication settings."""

    app_env: str
    minimoth_api_key: str = field(repr=False)
    minimoth_mode: str
    minimoth_request_timeout: int
    session_lifetime_days: int
    onboarding_session_minutes: int
    cookie_secure: bool
    otp_resend_cooldown_seconds: int
    otp_max_verify_attempts: int
    otp_max_sends_per_10_minutes: int
    minimoth_base_url: str = MINIMOTH_API_BASE_URL
    cookie_name: str = CUSTOMER_SESSION_COOKIE_NAME
    cookie_path: str = CUSTOMER_SESSION_COOKIE_PATH
    sandbox_otp_fallback_validity_minutes: int = SANDBOX_OTP_FALLBACK_VALIDITY_MINUTES


def _get_required_env(name: str, *, strip: bool = True) -> str:
    """Return a required non-empty environment variable or raise ValueError."""
    value = os.getenv(name)
    if value is None or not value.strip():
        raise ValueError(f"Missing or empty required environment variable: {name}")
    return value.strip() if strip else value


def _parse_port(raw_port: str) -> int:
    """Convert DB_PORT to an integer and validate its TCP port range."""
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError(
            f"Invalid DB_PORT value '{raw_port}': must be an integer between 1 and 65535."
        ) from exc

    if not 1 <= port <= 65535:
        raise ValueError(
            f"Invalid DB_PORT value {port}: must be between 1 and 65535."
        )
    return port


def _validate_ssl_mode(ssl_mode: str) -> str:
    """Validate that DB_SSL_MODE is a supported PostgreSQL SSL mode."""
    if ssl_mode not in VALID_SSL_MODES:
        allowed = ", ".join(sorted(VALID_SSL_MODES))
        raise ValueError(
            f"Invalid DB_SSL_MODE value '{ssl_mode}': must be one of {allowed}."
        )
    return ssl_mode


def _parse_bool_env(name: str, *, default: bool) -> bool:
    """Parse an optional boolean environment variable strictly."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default

    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False

    raise ValueError(
        f"Invalid {name} value '{raw}': must be 'true' or 'false'."
    )


def _parse_session_lifetime_hours() -> int:
    """Parse and validate ADMIN_SESSION_LIFETIME_HOURS."""
    raw = os.getenv("ADMIN_SESSION_LIFETIME_HOURS")
    if raw is None or not raw.strip():
        return DEFAULT_ADMIN_SESSION_LIFETIME_HOURS

    try:
        hours = int(raw.strip())
    except ValueError as exc:
        raise ValueError(
            f"Invalid ADMIN_SESSION_LIFETIME_HOURS value '{raw}': must be an integer."
        ) from exc

    if not 1 <= hours <= MAX_ADMIN_SESSION_LIFETIME_HOURS:
        raise ValueError(
            f"Invalid ADMIN_SESSION_LIFETIME_HOURS value {hours}: "
            f"must be between 1 and {MAX_ADMIN_SESSION_LIFETIME_HOURS}."
        )
    return hours


def _parse_trusted_origins() -> tuple[str, ...]:
    """Parse and validate comma-separated ADMIN_TRUSTED_ORIGINS (no wildcards)."""
    raw = os.getenv("ADMIN_TRUSTED_ORIGINS")
    source = (
        raw.strip()
        if raw is not None and raw.strip()
        else DEFAULT_ADMIN_TRUSTED_ORIGINS
    )

    origins: list[str] = []
    for item in source.split(","):
        candidate = item.strip().rstrip("/")
        if not candidate:
            continue
        if candidate == "*" or "*" in candidate:
            raise ValueError(
                "Invalid ADMIN_TRUSTED_ORIGINS: wildcard '*' is not permitted "
                "for credentialed admin authentication."
            )

        parsed = urlsplit(candidate)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                f"Invalid origin '{candidate}' in ADMIN_TRUSTED_ORIGINS: "
                "must be a valid scheme://host[:port] origin without path or query."
            )

        normalized_origin = f"{parsed.scheme}://{parsed.netloc.lower()}"
        if normalized_origin not in origins:
            origins.append(normalized_origin)

    if not origins:
        raise ValueError(
            "ADMIN_TRUSTED_ORIGINS must specify at least one valid origin."
        )

    return tuple(origins)


def load_db_config() -> DatabaseConfig:
    """Load and validate database settings from the environment."""
    return DatabaseConfig(
        host=_get_required_env("DB_HOST"),
        port=_parse_port(_get_required_env("DB_PORT")),
        name=_get_required_env("DB_NAME"),
        user=_get_required_env("DB_USER"),
        password=_get_required_env("DB_PASSWORD", strip=False),
        ssl_mode=_validate_ssl_mode(_get_required_env("DB_SSL_MODE")),
    )


def load_auth_config() -> AuthConfig:
    """Load and validate administrator session authentication settings."""
    return AuthConfig(
        session_lifetime_hours=_parse_session_lifetime_hours(),
        # Default to Secure=True unless explicitly disabled for local HTTP dev.
        cookie_secure=_parse_bool_env("ADMIN_COOKIE_SECURE", default=True),
        trusted_origins=_parse_trusted_origins(),
    )


def _parse_int_env(
    name: str, *, default: int, min_value: int, max_value: int
) -> int:
    """Parse and range-check an optional integer environment variable."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default

    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(
            f"Invalid {name} value '{raw}': must be an integer."
        ) from exc

    if not min_value <= value <= max_value:
        raise ValueError(
            f"Invalid {name} value {value}: must be between {min_value} and {max_value}."
        )
    return value


def _parse_choice_env(name: str, *, default: str, allowed: frozenset[str]) -> str:
    """Parse and validate an optional enum-like string environment variable."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default

    normalized = raw.strip().lower()
    if normalized not in allowed:
        allowed_str = ", ".join(sorted(allowed))
        raise ValueError(
            f"Invalid {name} value '{raw}': must be one of {allowed_str}."
        )
    return normalized


def load_customer_auth_config() -> CustomerAuthConfig:
    """Load and validate customer authentication and MiniMoth OTP settings."""
    app_env = _parse_choice_env(
        "APP_ENV", default=DEFAULT_APP_ENV, allowed=VALID_APP_ENVS
    )
    minimoth_mode = _parse_choice_env(
        "MINIMOTH_MODE", default=DEFAULT_MINIMOTH_MODE, allowed=VALID_MINIMOTH_MODES
    )
    raw_api_key = os.getenv("MINIMOTH_API_KEY")
    minimoth_api_key = raw_api_key.strip() if raw_api_key is not None else ""

    cookie_secure = _parse_bool_env("CUSTOMER_COOKIE_SECURE", default=True)

    # Strict production fail-safe validation.
    if app_env == "production":
        if not minimoth_api_key:
            raise ValueError(
                "Missing or empty required environment variable in production: MINIMOTH_API_KEY"
            )
        if minimoth_mode != "live":
            raise ValueError(
                "Invalid MINIMOTH_MODE in production: must be 'live'."
            )
        if minimoth_api_key.startswith("mm_test_") or not minimoth_api_key.startswith(
            "mm_live_"
        ):
            raise ValueError(
                "Invalid MINIMOTH_API_KEY in production: test or non-live keys are forbidden."
            )
        if not cookie_secure:
            raise ValueError(
                "Invalid CUSTOMER_COOKIE_SECURE in production: must be 'true'."
            )

    # Key/mode consistency checks across all environments when a key is supplied.
    if minimoth_api_key:
        if minimoth_mode == "test" and minimoth_api_key.startswith("mm_live_"):
            raise ValueError(
                "MINIMOTH_MODE is 'test' but MINIMOTH_API_KEY appears to be a live key."
            )
        if minimoth_mode == "live" and minimoth_api_key.startswith("mm_test_"):
            raise ValueError(
                "MINIMOTH_MODE is 'live' but MINIMOTH_API_KEY appears to be a test key."
            )

    return CustomerAuthConfig(
        app_env=app_env,
        minimoth_api_key=minimoth_api_key,
        minimoth_mode=minimoth_mode,
        minimoth_request_timeout=_parse_int_env(
            "MINIMOTH_REQUEST_TIMEOUT",
            default=DEFAULT_MINIMOTH_REQUEST_TIMEOUT,
            min_value=MIN_MINIMOTH_REQUEST_TIMEOUT,
            max_value=MAX_MINIMOTH_REQUEST_TIMEOUT,
        ),
        session_lifetime_days=_parse_int_env(
            "CUSTOMER_SESSION_LIFETIME_DAYS",
            default=DEFAULT_CUSTOMER_SESSION_LIFETIME_DAYS,
            min_value=MIN_CUSTOMER_SESSION_LIFETIME_DAYS,
            max_value=MAX_CUSTOMER_SESSION_LIFETIME_DAYS,
        ),
        onboarding_session_minutes=_parse_int_env(
            "CUSTOMER_ONBOARDING_SESSION_MINUTES",
            default=DEFAULT_CUSTOMER_ONBOARDING_SESSION_MINUTES,
            min_value=MIN_CUSTOMER_ONBOARDING_SESSION_MINUTES,
            max_value=MAX_CUSTOMER_ONBOARDING_SESSION_MINUTES,
        ),
        cookie_secure=cookie_secure,
        otp_resend_cooldown_seconds=_parse_int_env(
            "CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS",
            default=DEFAULT_CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS,
            min_value=MIN_CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS,
            max_value=MAX_CUSTOMER_OTP_RESEND_COOLDOWN_SECONDS,
        ),
        otp_max_verify_attempts=_parse_int_env(
            "CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS",
            default=DEFAULT_CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS,
            min_value=MIN_CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS,
            max_value=MAX_CUSTOMER_OTP_MAX_VERIFY_ATTEMPTS,
        ),
        otp_max_sends_per_10_minutes=_parse_int_env(
            "CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES",
            default=DEFAULT_CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES,
            min_value=MIN_CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES,
            max_value=MAX_CUSTOMER_OTP_MAX_SENDS_PER_10_MINUTES,
        ),
    )


db_config = load_db_config()
auth_config = load_auth_config()
customer_auth_config = load_customer_auth_config()
