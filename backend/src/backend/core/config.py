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


db_config = load_db_config()
auth_config = load_auth_config()
