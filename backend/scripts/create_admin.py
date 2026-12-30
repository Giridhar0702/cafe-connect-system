"""Manual CLI script to provision an administrator account in app_auth.admins.

Usage (from the backend/ directory):
    uv run python scripts/create_admin.py
    uv run python scripts/create_admin.py --username your_admin_username
"""

import argparse
from getpass import getpass
from pathlib import Path
import secrets
import sys
from typing import Callable

import psycopg

# Ensure src/ is importable if executed directly without editable install.
SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from backend.core.exceptions import DuplicateAdminUsernameError  # noqa: E402
from backend.core.security import hash_password  # noqa: E402
from backend.modules.auth import repository  # noqa: E402

MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 100
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 256


def validate_admin_username(raw_username: str) -> str:
    """Validate and normalize an administrator username."""
    username = raw_username.strip()
    if len(username) < MIN_USERNAME_LENGTH:
        raise ValueError(
            f"Username must be at least {MIN_USERNAME_LENGTH} characters long."
        )
    if len(username) > MAX_USERNAME_LENGTH:
        raise ValueError(
            f"Username must be at most {MAX_USERNAME_LENGTH} characters long."
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in username):
        raise ValueError(
            "Username must not contain whitespace or control characters."
        )
    return username


def validate_admin_password(password: str, *, username: str) -> None:
    """Validate password strength without ever echoing the password in error messages."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be at most {MAX_PASSWORD_LENGTH} characters long."
        )
    if "\x00" in password:
        raise ValueError("Password contains invalid null characters.")

    has_lower = any(ch.islower() for ch in password)
    has_upper = any(ch.isupper() for ch in password)
    has_digit_or_symbol = any(
        ch.isdigit() or (not ch.isalnum() and not ch.isspace())
        for ch in password
    )
    if not (has_lower and has_upper and has_digit_or_symbol):
        raise ValueError(
            "Password must include at least one uppercase letter, "
            "one lowercase letter, and one number or special character."
        )

    if username.lower() in password.lower():
        raise ValueError("Password must not contain the username.")


def provision_admin_interactive(
    *,
    initial_username: str | None = None,
    input_fn: Callable[[str], str] = input,
    password_fn: Callable[[str], str] = getpass,
) -> int:
    """Prompt for credentials, validate them, and create the administrator account."""
    try:
        raw_username = (
            initial_username
            if initial_username is not None
            else input_fn("Administrator username: ")
        )
        username = validate_admin_username(raw_username)

        existing_admin = repository.get_admin_by_username(username)
        if existing_admin is not None:
            print(
                f"Error: An administrator with username '{username}' already exists.",
                file=sys.stderr,
            )
            return 1

        password = password_fn(
            f"Password (minimum {MIN_PASSWORD_LENGTH} characters): "
        )
        confirm_password = password_fn("Confirm password: ")

        if not secrets.compare_digest(password, confirm_password):
            print("Error: Password confirmation does not match.", file=sys.stderr)
            return 1

        validate_admin_password(password, username=username)

        password_hash = hash_password(password)
        created_admin = repository.create_admin(
            username=username,
            password_hash=password_hash,
        )

        print(
            f"Administrator account created successfully: "
            f"username='{created_admin.username}', id='{created_admin.id}'"
        )
        return 0

    except ValueError as exc:
        print(f"Validation error: {exc}", file=sys.stderr)
        return 1
    except DuplicateAdminUsernameError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except psycopg.Error as exc:
        print(
            f"Database error while creating administrator ({type(exc).__name__}).",
            file=sys.stderr,
        )
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.", file=sys.stderr)
        return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse optional CLI arguments (never accepts passwords via CLI flags)."""
    parser = argparse.ArgumentParser(
        description="Provision a Cafe Connect administrator account."
    )
    parser.add_argument(
        "--username",
        type=str,
        default=None,
        help="Administrator username (if omitted, prompted interactively).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return provision_admin_interactive(initial_username=args.username)


if __name__ == "__main__":
    raise SystemExit(main())
