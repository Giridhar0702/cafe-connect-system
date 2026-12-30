"""Application configuration loaded from environment variables."""

from dataclasses import dataclass, field
import os
from pathlib import Path

from dotenv import load_dotenv

# Resolve backend/.env independently of the current working directory.
ENV_FILE_PATH = Path(__file__).resolve().parents[3] / ".env"

VALID_SSL_MODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)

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


db_config = load_db_config()
