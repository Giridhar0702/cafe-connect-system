"""Automated test suite for administrator login and server-side session authentication.

Uses in-memory mocked database operations so no test records are ever written to
the live Supabase PostgreSQL database.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import io
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi import Depends
from fastapi.testclient import TestClient
import psycopg
from pydantic import ValidationError

# Allow importing scripts/create_admin.py for unit testing its validation logic.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from backend.core import config  # noqa: E402
from backend.core.config import AuthConfig, load_auth_config  # noqa: E402
from backend.core.security import (  # noqa: E402
    BoundedLoginRateLimiter,
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)
from backend.main import create_app  # noqa: E402
from backend.modules.auth import repository  # noqa: E402
from backend.modules.auth.router import (  # noqa: E402
    CSRF_HEADER_NAME,
    login_rate_limiter,
    require_admin,
    require_csrf_protection,
)
from backend.modules.auth.schemas import (  # noqa: E402
    AdminLoginRequest,
    AdminPublic,
)
from scripts import create_admin as create_admin_script  # noqa: E402

TRUSTED_ORIGIN = "http://localhost:5173"
VALID_PASSWORD = "CorrectHorseBatteryStaple!99"
WRONG_PASSWORD = "WrongHorseBatteryStaple!00"


class FakeInMemoryAuthDB:
    """In-memory fake backing store simulating app_auth.admins & app_auth.admin_sessions."""

    def __init__(self) -> None:
        self.admins: dict[UUID, repository.AdminRecord] = {}
        self.sessions_by_hash: dict[str, repository.AdminSessionRecord] = {}

    def add_admin(
        self,
        *,
        username: str,
        password: str,
        is_active: bool = True,
    ) -> repository.AdminRecord:
        now = datetime.now(timezone.utc)
        record = repository.AdminRecord(
            id=uuid4(),
            username=username,
            password_hash=hash_password(password),
            is_active=is_active,
            created_at=now,
            updated_at=now,
        )
        self.admins[record.id] = record
        return record

    def get_admin_by_username(
        self, username: str
    ) -> repository.AdminRecord | None:
        target = username.lower()
        for admin in self.admins.values():
            if admin.username.lower() == target:
                return admin
        return None

    def create_admin_session(
        self,
        *,
        admin_id: UUID,
        token_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> repository.AdminSessionRecord:
        record = repository.AdminSessionRecord(
            id=uuid4(),
            admin_id=admin_id,
            token_hash=token_hash,
            created_at=created_at,
            expires_at=expires_at,
            revoked_at=None,
        )
        self.sessions_by_hash[token_hash] = record
        return record

    def get_admin_session_by_token_hash(
        self, token_hash: str
    ) -> repository.AdminSessionWithAdminRecord | None:
        session = self.sessions_by_hash.get(token_hash)
        if session is None:
            return None
        admin = self.admins.get(session.admin_id)
        if admin is None:
            return None
        return repository.AdminSessionWithAdminRecord(
            session_id=session.id,
            admin_id=admin.id,
            created_at=session.created_at,
            expires_at=session.expires_at,
            revoked_at=session.revoked_at,
            admin_username=admin.username,
            admin_is_active=admin.is_active,
        )

    def revoke_admin_session_by_token_hash(self, token_hash: str) -> bool:
        session = self.sessions_by_hash.get(token_hash)
        if session is None or session.revoked_at is not None:
            return False
        revoked_at = max(datetime.now(timezone.utc), session.created_at)
        self.sessions_by_hash[token_hash] = repository.AdminSessionRecord(
            id=session.id,
            admin_id=session.admin_id,
            token_hash=session.token_hash,
            created_at=session.created_at,
            expires_at=session.expires_at,
            revoked_at=revoked_at,
        )
        return True


class AdminAuthenticationAPITests(unittest.TestCase):
    """End-to-end API tests against FastAPI TestClient with mocked repository."""

    def setUp(self) -> None:
        login_rate_limiter.reset()
        self.fake_db = FakeInMemoryAuthDB()
        self.active_admin = self.fake_db.add_admin(
            username="CafeAdmin",
            password=VALID_PASSWORD,
            is_active=True,
        )
        self.disabled_admin = self.fake_db.add_admin(
            username="DisabledAdmin",
            password=VALID_PASSWORD,
            is_active=False,
        )

        self.test_auth_config = AuthConfig(
            session_lifetime_hours=8,
            cookie_secure=True,
            trusted_origins=(TRUSTED_ORIGIN,),
        )
        self.config_patcher = patch.object(
            config, "auth_config", self.test_auth_config
        )
        self.config_patcher.start()

        self.get_admin_patcher = patch.object(
            repository,
            "get_admin_by_username",
            side_effect=self.fake_db.get_admin_by_username,
        )
        self.create_session_patcher = patch.object(
            repository,
            "create_admin_session",
            side_effect=self.fake_db.create_admin_session,
        )
        self.get_session_patcher = patch.object(
            repository,
            "get_admin_session_by_token_hash",
            side_effect=self.fake_db.get_admin_session_by_token_hash,
        )
        self.revoke_session_patcher = patch.object(
            repository,
            "revoke_admin_session_by_token_hash",
            side_effect=self.fake_db.revoke_admin_session_by_token_hash,
        )
        self.get_admin_patcher.start()
        self.create_session_patcher.start()
        self.get_session_patcher.start()
        self.revoke_session_patcher.start()

        app = create_app()

        @app.get("/api/v1/admin/protected-check")
        def protected_endpoint(
            current_admin: AdminPublic = Depends(require_admin),
        ) -> dict[str, str]:
            return {
                "id": str(current_admin.id),
                "username": current_admin.username,
            }

        @app.post(
            "/api/v1/admin/protected-write",
            dependencies=[Depends(require_csrf_protection)],
        )
        def protected_write_endpoint(
            current_admin: AdminPublic = Depends(require_admin),
        ) -> dict[str, str]:
            return {"status": "ok", "admin": current_admin.username}

        self.client = TestClient(app, base_url="https://testserver")

    def tearDown(self) -> None:
        self.revoke_session_patcher.stop()
        self.get_session_patcher.stop()
        self.create_session_patcher.stop()
        self.get_admin_patcher.stop()
        self.config_patcher.stop()
        login_rate_limiter.reset()

    def test_successful_login_sets_cookie_and_stores_hashed_session(self) -> None:
        response = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("cache-control"), "no-store")

        body = response.json()
        self.assertEqual(
            body,
            {
                "message": "Login successful",
                "admin": {
                    "id": str(self.active_admin.id),
                    "username": "CafeAdmin",
                },
            },
        )

        # Verify cookie attributes
        set_cookie_header = response.headers.get("set-cookie", "")
        self.assertIn("admin_session=", set_cookie_header)
        self.assertIn("HttpOnly", set_cookie_header)
        self.assertIn("Secure", set_cookie_header)
        self.assertIn("Path=/api/v1/admin", set_cookie_header)
        self.assertIn("SameSite=lax", set_cookie_header)
        self.assertNotIn("Domain=", set_cookie_header)
        self.assertIn("Max-Age=28800", set_cookie_header)

        raw_cookie_token = response.cookies.get("admin_session")
        self.assertIsNotNone(raw_cookie_token)
        assert raw_cookie_token is not None

        # Verify raw token, token hash, and password hash never appear in JSON response
        raw_text = response.text
        expected_hash = hash_session_token(raw_cookie_token)
        self.assertEqual(len(expected_hash), 64)
        self.assertRegex(expected_hash, r"^[0-9a-f]{64}$")
        self.assertNotIn(raw_cookie_token, raw_text)
        self.assertNotIn(expected_hash, raw_text)
        self.assertNotIn(VALID_PASSWORD, raw_text)
        self.assertNotIn(self.active_admin.password_hash, raw_text)

        # Verify only SHA-256 hash is stored in DB and expires_at matches cookie expires
        self.assertIn(expected_hash, self.fake_db.sessions_by_hash)
        self.assertNotIn(raw_cookie_token, self.fake_db.sessions_by_hash)
        stored_session = self.fake_db.sessions_by_hash[expected_hash]
        self.assertEqual(stored_session.admin_id, self.active_admin.id)

        expires_match = re.search(r"expires=([^;]+)", set_cookie_header)
        self.assertIsNotNone(expires_match)
        assert expires_match is not None
        cookie_expires_dt = parsedate_to_datetime(expires_match.group(1))
        self.assertEqual(
            int(cookie_expires_dt.timestamp()),
            int(stored_session.expires_at.timestamp()),
        )

    def test_cookie_secure_false_when_explicitly_configured_for_local_http(self) -> None:
        local_config = AuthConfig(
            session_lifetime_hours=8,
            cookie_secure=False,
            trusted_origins=(TRUSTED_ORIGIN,),
        )
        with patch.object(config, "auth_config", local_config):
            http_client = TestClient(create_app(), base_url="http://localhost:8000")
            response = http_client.post(
                "/api/v1/admin/auth/login",
                headers={"Origin": TRUSTED_ORIGIN},
                json={"username": "CafeAdmin", "password": VALID_PASSWORD},
            )
            self.assertEqual(response.status_code, 200)
            set_cookie = response.headers.get("set-cookie", "")
            self.assertIn("HttpOnly", set_cookie)
            self.assertNotIn("Secure", set_cookie)

    def test_case_insensitive_username_login(self) -> None:
        response = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "  cAfEaDmIn  ", "password": VALID_PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["admin"]["username"], "CafeAdmin")

    def test_incorrect_password_returns_generic_401_and_creates_no_session(self) -> None:
        response = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": WRONG_PASSWORD},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(
            response.json(), {"detail": "Invalid username or password"}
        )
        self.assertEqual(len(self.fake_db.sessions_by_hash), 0)
        self.assertNotIn("set-cookie", response.headers)

    def test_nonexistent_username_runs_dummy_verify_and_returns_same_401(self) -> None:
        with patch(
            "backend.modules.auth.service.verify_dummy_password"
        ) as mock_dummy:
            response = self.client.post(
                "/api/v1/admin/auth/login",
                headers={"Origin": TRUSTED_ORIGIN},
                json={"username": "NoSuchAdmin", "password": VALID_PASSWORD},
            )
            mock_dummy.assert_called_once_with(VALID_PASSWORD)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(), {"detail": "Invalid username or password"}
        )
        self.assertEqual(len(self.fake_db.sessions_by_hash), 0)

    def test_disabled_admin_login_returns_same_generic_401(self) -> None:
        response = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "DisabledAdmin", "password": VALID_PASSWORD},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(), {"detail": "Invalid username or password"}
        )
        self.assertEqual(len(self.fake_db.sessions_by_hash), 0)

    def test_require_admin_accepts_valid_session_and_ignores_spoofed_headers(self) -> None:
        login_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )
        self.assertEqual(login_resp.status_code, 200)

        check_resp = self.client.get(
            "/api/v1/admin/protected-check",
            headers={
                "X-Admin-Id": str(uuid4()),
                "X-Role": "superadmin",
            },
        )
        self.assertEqual(check_resp.status_code, 200)
        self.assertEqual(
            check_resp.json(),
            {
                "id": str(self.active_admin.id),
                "username": "CafeAdmin",
            },
        )

    def test_require_admin_rejects_missing_cookie(self) -> None:
        # Even if frontend claims admin headers, missing session cookie must 401.
        resp = self.client.get(
            "/api/v1/admin/protected-check",
            headers={"X-Admin-Id": str(self.active_admin.id), "X-Is-Admin": "true"},
        )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")

    def test_require_admin_rejects_invalid_session_token(self) -> None:
        self.client.cookies.set(
            "admin_session", "unknown_token_value", path="/api/v1/admin"
        )
        resp = self.client.get("/api/v1/admin/protected-check")
        self.assertEqual(resp.status_code, 401)

    def test_require_admin_rejects_expired_session(self) -> None:
        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        now = datetime.now(timezone.utc)
        self.fake_db.sessions_by_hash[token_hash] = repository.AdminSessionRecord(
            id=uuid4(),
            admin_id=self.active_admin.id,
            token_hash=token_hash,
            created_at=now - timedelta(hours=9),
            expires_at=now - timedelta(seconds=1),
            revoked_at=None,
        )

        self.client.cookies.set("admin_session", raw_token, path="/api/v1/admin")
        resp = self.client.get("/api/v1/admin/protected-check")
        self.assertEqual(resp.status_code, 401)

    def test_require_admin_rejects_revoked_session(self) -> None:
        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        now = datetime.now(timezone.utc)
        self.fake_db.sessions_by_hash[token_hash] = repository.AdminSessionRecord(
            id=uuid4(),
            admin_id=self.active_admin.id,
            token_hash=token_hash,
            created_at=now - timedelta(hours=1),
            expires_at=now + timedelta(hours=7),
            revoked_at=now - timedelta(minutes=5),
        )

        self.client.cookies.set("admin_session", raw_token, path="/api/v1/admin")
        resp = self.client.get("/api/v1/admin/protected-check")
        self.assertEqual(resp.status_code, 401)

    def test_require_admin_rejects_session_for_disabled_admin(self) -> None:
        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        now = datetime.now(timezone.utc)
        self.fake_db.sessions_by_hash[token_hash] = repository.AdminSessionRecord(
            id=uuid4(),
            admin_id=self.disabled_admin.id,
            token_hash=token_hash,
            created_at=now - timedelta(minutes=10),
            expires_at=now + timedelta(hours=7),
            revoked_at=None,
        )

        self.client.cookies.set("admin_session", raw_token, path="/api/v1/admin")
        resp = self.client.get("/api/v1/admin/protected-check")
        self.assertEqual(resp.status_code, 401)

    def test_invalid_login_request_bodies_never_leak_password(self) -> None:
        sentinel_secret = "UltraSensitivePasswordValue_987654321!"
        long_secret = sentinel_secret + ("X" * 300)

        invalid_payloads: list[object] = [
            {"username": "", "password": sentinel_secret},
            {"username": "a" * 101, "password": sentinel_secret},
            {"username": "admin", "password": ""},
            {"username": "admin", "password": long_secret},
            {
                "username": "admin",
                "password": sentinel_secret,
                "extra_field": True,
            },
            {"username": "admin"},
            sentinel_secret,
        ]

        for payload in invalid_payloads:
            resp = self.client.post(
                "/api/v1/admin/auth/login",
                headers={"Origin": TRUSTED_ORIGIN},
                json=payload,
            )
            self.assertEqual(resp.status_code, 422)
            self.assertEqual(resp.headers.get("cache-control"), "no-store")
            self.assertNotIn(sentinel_secret, resp.text)

        # Malformed JSON containing a password must also never echo the raw body
        malformed_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={
                "Origin": TRUSTED_ORIGIN,
                "Content-Type": "application/json",
            },
            content=f'{{"username": "admin", "password": "{sentinel_secret}"',
        )
        self.assertEqual(malformed_resp.status_code, 422)
        self.assertEqual(
            malformed_resp.headers.get("cache-control"), "no-store"
        )
        self.assertNotIn(sentinel_secret, malformed_resp.text)

        # Also check direct Pydantic schema error inspection
        with self.assertRaises(ValidationError) as ctx:
            AdminLoginRequest(username="admin", password=long_secret)
        self.assertNotIn(sentinel_secret, str(ctx.exception))
        self.assertNotIn(sentinel_secret, ctx.exception.json())

    def test_untrusted_browser_origins_are_rejected(self) -> None:
        untrusted_headers_cases = [
            {"Origin": "https://evil.example.com"},
            {"Origin": "null"},
            {"Referer": "https://evil.example.com/phishing"},
            {"Sec-Fetch-Site": "cross-site"},
        ]

        for headers in untrusted_headers_cases:
            resp = self.client.post(
                "/api/v1/admin/auth/login",
                headers=headers,
                json={"username": "CafeAdmin", "password": VALID_PASSWORD},
            )
            self.assertEqual(resp.status_code, 403, f"Failed for headers={headers}")
            self.assertEqual(resp.headers.get("cache-control"), "no-store")
            self.assertEqual(len(self.fake_db.sessions_by_hash), 0)

    def test_wildcard_trusted_origin_is_rejected_by_config(self) -> None:
        with patch.dict("os.environ", {"ADMIN_TRUSTED_ORIGINS": "*"}):
            with self.assertRaises(ValueError):
                load_auth_config()

    def test_repeated_login_attempts_are_rate_limited(self) -> None:
        # First 5 attempts for the same (client, normalized username) are processed
        for attempt_case in ["CafeAdmin", "cafeadmin", "CAFEADMIN", "CafeAdmin", "cafeadmin"]:
            resp = self.client.post(
                "/api/v1/admin/auth/login",
                headers={"Origin": TRUSTED_ORIGIN},
                json={"username": attempt_case, "password": WRONG_PASSWORD},
            )
            self.assertEqual(resp.status_code, 401)

        # 6th attempt must be blocked with HTTP 429 before touching authentication
        with patch("backend.modules.auth.service.authenticate_admin") as mock_auth:
            blocked_resp = self.client.post(
                "/api/v1/admin/auth/login",
                headers={"Origin": TRUSTED_ORIGIN},
                json={"username": "CAFEADMIN", "password": VALID_PASSWORD},
            )
            mock_auth.assert_not_called()

        self.assertEqual(blocked_resp.status_code, 429)
        self.assertEqual(blocked_resp.headers.get("cache-control"), "no-store")
        self.assertIn("retry-after", blocked_resp.headers)

    def test_in_memory_rate_limiter_storage_is_bounded(self) -> None:
        limiter = BoundedLoginRateLimiter(
            max_attempts_per_account=3,
            max_attempts_per_ip=10,
            window_seconds=60.0,
            max_keys=10,
        )
        for idx in range(50):
            limiter.check_and_record(
                client_id=f"10.0.0.{idx}",
                username=f"user_{idx}",
            )
        self.assertLessEqual(limiter.tracked_key_count, 10)

    def test_database_failure_returns_503_without_leaking_sensitive_details(self) -> None:
        sensitive_db_error = psycopg.OperationalError(
            "connection to server at 'db.secret-host.internal' failed: password=SuperSecretDBPassword"
        )
        with patch.object(
            repository, "get_admin_by_username", side_effect=sensitive_db_error
        ):
            with self.assertLogs("backend.modules.auth.router", level="ERROR") as captured:
                resp = self.client.post(
                    "/api/v1/admin/auth/login",
                    headers={"Origin": TRUSTED_ORIGIN},
                    json={"username": "CafeAdmin", "password": VALID_PASSWORD},
                )

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        self.assertNotIn("SuperSecretDBPassword", resp.text)
        self.assertNotIn("db.secret-host.internal", resp.text)
        self.assertNotIn(VALID_PASSWORD, resp.text)

        combined_logs = "\n".join(captured.output)
        self.assertNotIn("SuperSecretDBPassword", combined_logs)
        self.assertNotIn("db.secret-host.internal", combined_logs)
        self.assertNotIn(VALID_PASSWORD, combined_logs)

        # Also verify DB failure inside require_admin()
        self.client.cookies.set(
            "admin_session", generate_session_token(), path="/api/v1/admin"
        )
        with patch.object(
            repository,
            "get_admin_session_by_token_hash",
            side_effect=sensitive_db_error,
        ):
            protected_resp = self.client.get("/api/v1/admin/protected-check")
        self.assertEqual(protected_resp.status_code, 503)
        self.assertNotIn("SuperSecretDBPassword", protected_resp.text)

    def test_me_returns_safe_admin_identity_for_valid_session(self) -> None:
        login_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )
        self.assertEqual(login_resp.status_code, 200)
        raw_token = login_resp.cookies.get("admin_session")
        assert raw_token is not None

        me_resp = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(me_resp.status_code, 200)
        self.assertEqual(me_resp.headers.get("cache-control"), "no-store")
        self.assertEqual(
            me_resp.json(),
            {
                "admin": {
                    "id": str(self.active_admin.id),
                    "username": "CafeAdmin",
                }
            },
        )
        self.assertNotIn(raw_token, me_resp.text)
        self.assertNotIn(hash_session_token(raw_token), me_resp.text)
        self.assertNotIn(self.active_admin.password_hash, me_resp.text)

    def test_me_rejects_missing_invalid_expired_revoked_and_disabled_sessions(
        self,
    ) -> None:
        # Missing cookie
        resp_missing = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(resp_missing.status_code, 401)
        self.assertEqual(resp_missing.headers.get("cache-control"), "no-store")

        # Invalid token
        self.client.cookies.set(
            "admin_session", "invalid_session_token", path="/api/v1/admin"
        )
        resp_invalid = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(resp_invalid.status_code, 401)

        now = datetime.now(timezone.utc)

        # Expired session
        expired_token = generate_session_token()
        expired_hash = hash_session_token(expired_token)
        self.fake_db.sessions_by_hash[expired_hash] = (
            repository.AdminSessionRecord(
                id=uuid4(),
                admin_id=self.active_admin.id,
                token_hash=expired_hash,
                created_at=now - timedelta(hours=9),
                expires_at=now - timedelta(seconds=1),
                revoked_at=None,
            )
        )
        self.client.cookies.set(
            "admin_session", expired_token, path="/api/v1/admin"
        )
        resp_expired = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(resp_expired.status_code, 401)

        # Revoked session
        revoked_token = generate_session_token()
        revoked_hash = hash_session_token(revoked_token)
        self.fake_db.sessions_by_hash[revoked_hash] = (
            repository.AdminSessionRecord(
                id=uuid4(),
                admin_id=self.active_admin.id,
                token_hash=revoked_hash,
                created_at=now - timedelta(hours=1),
                expires_at=now + timedelta(hours=7),
                revoked_at=now - timedelta(minutes=1),
            )
        )
        self.client.cookies.set(
            "admin_session", revoked_token, path="/api/v1/admin"
        )
        resp_revoked = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(resp_revoked.status_code, 401)

        # Disabled administrator account
        disabled_token = generate_session_token()
        disabled_hash = hash_session_token(disabled_token)
        self.fake_db.sessions_by_hash[disabled_hash] = (
            repository.AdminSessionRecord(
                id=uuid4(),
                admin_id=self.disabled_admin.id,
                token_hash=disabled_hash,
                created_at=now - timedelta(minutes=5),
                expires_at=now + timedelta(hours=7),
                revoked_at=None,
            )
        )
        self.client.cookies.set(
            "admin_session", disabled_token, path="/api/v1/admin"
        )
        resp_disabled = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(resp_disabled.status_code, 401)

    def test_logout_revokes_session_clears_cookie_and_blocks_future_me_calls(
        self,
    ) -> None:
        login_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )
        self.assertEqual(login_resp.status_code, 200)
        raw_token = login_resp.cookies.get("admin_session")
        assert raw_token is not None
        token_hash = hash_session_token(raw_token)

        logout_resp = self.client.post(
            "/api/v1/admin/auth/logout",
            headers={
                "Origin": TRUSTED_ORIGIN,
                CSRF_HEADER_NAME: "1",
            },
        )
        self.assertEqual(logout_resp.status_code, 204)
        self.assertEqual(logout_resp.content, b"")
        self.assertEqual(logout_resp.headers.get("cache-control"), "no-store")

        # Verify cookie deletion matches login cookie attributes
        set_cookie = logout_resp.headers.get("set-cookie", "")
        self.assertIn("admin_session=", set_cookie)
        self.assertIn("Max-Age=0", set_cookie)
        self.assertIn("Path=/api/v1/admin", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("Secure", set_cookie)
        self.assertIn("SameSite=lax", set_cookie)
        self.assertNotIn("Domain=", set_cookie)

        # Verify DB session is revoked (NOT deleted) and admin account preserved
        self.assertIn(token_hash, self.fake_db.sessions_by_hash)
        self.assertIsNotNone(self.fake_db.sessions_by_hash[token_hash].revoked_at)
        self.assertIn(self.active_admin.id, self.fake_db.admins)

        # Replaying the previously valid cookie token must be rejected with 401
        self.client.cookies.set(
            "admin_session", raw_token, path="/api/v1/admin"
        )
        me_after_logout = self.client.get("/api/v1/admin/auth/me")
        self.assertEqual(me_after_logout.status_code, 401)

    def test_logout_is_idempotent_for_repeated_expired_and_missing_cookies(
        self,
    ) -> None:
        # 1. Logout without any cookie
        resp_no_cookie = self.client.post(
            "/api/v1/admin/auth/logout",
            headers={
                "Origin": TRUSTED_ORIGIN,
                CSRF_HEADER_NAME: "1",
            },
        )
        self.assertEqual(resp_no_cookie.status_code, 204)
        self.assertIn("Max-Age=0", resp_no_cookie.headers.get("set-cookie", ""))

        # 2. Login then logout twice with the same cookie
        login_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )
        raw_token = login_resp.cookies.get("admin_session")
        assert raw_token is not None

        first_logout = self.client.post(
            "/api/v1/admin/auth/logout",
            headers={"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "1"},
        )
        self.assertEqual(first_logout.status_code, 204)

        self.client.cookies.set(
            "admin_session", raw_token, path="/api/v1/admin"
        )
        second_logout = self.client.post(
            "/api/v1/admin/auth/logout",
            headers={"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "1"},
        )
        self.assertEqual(second_logout.status_code, 204)
        self.assertIn("Max-Age=0", second_logout.headers.get("set-cookie", ""))

        # 3. Logout with an already-expired session cookie
        expired_token = generate_session_token()
        expired_hash = hash_session_token(expired_token)
        now = datetime.now(timezone.utc)
        self.fake_db.sessions_by_hash[expired_hash] = (
            repository.AdminSessionRecord(
                id=uuid4(),
                admin_id=self.active_admin.id,
                token_hash=expired_hash,
                created_at=now - timedelta(hours=10),
                expires_at=now - timedelta(hours=2),
                revoked_at=None,
            )
        )
        self.client.cookies.set(
            "admin_session", expired_token, path="/api/v1/admin"
        )
        expired_logout = self.client.post(
            "/api/v1/admin/auth/logout",
            headers={"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "1"},
        )
        self.assertEqual(expired_logout.status_code, 204)
        self.assertIsNotNone(
            self.fake_db.sessions_by_hash[expired_hash].revoked_at
        )

    def test_logout_rejects_missing_or_invalid_csrf_header_and_untrusted_origins(
        self,
    ) -> None:
        login_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )
        raw_token = login_resp.cookies.get("admin_session")
        assert raw_token is not None
        token_hash = hash_session_token(raw_token)

        rejected_header_sets = [
            {"Origin": TRUSTED_ORIGIN},  # Missing CSRF header
            {"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: ""},  # Empty CSRF header
            {"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "0"},  # Wrong value
            {"Origin": "https://evil.example.com", CSRF_HEADER_NAME: "1"},
            {"Origin": "null", CSRF_HEADER_NAME: "1"},
            {"Referer": "https://evil.example.com/csrf", CSRF_HEADER_NAME: "1"},
            {"Sec-Fetch-Site": "cross-site", CSRF_HEADER_NAME: "1"},
        ]

        for headers in rejected_header_sets:
            resp = self.client.post(
                "/api/v1/admin/auth/logout",
                headers=headers,
            )
            self.assertEqual(resp.status_code, 403, f"Failed for headers={headers}")
            self.assertEqual(resp.headers.get("cache-control"), "no-store")
            self.assertNotIn("set-cookie", resp.headers)
            # Session must remain unrevoked after rejected CSRF requests
            self.assertIsNone(
                self.fake_db.sessions_by_hash[token_hash].revoked_at
            )

        # Reusable dependency works on future admin write endpoints too
        blocked_write = self.client.post(
            "/api/v1/admin/protected-write",
            headers={"Origin": TRUSTED_ORIGIN},
        )
        self.assertEqual(blocked_write.status_code, 403)

        allowed_write = self.client.post(
            "/api/v1/admin/protected-write",
            headers={"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "1"},
        )
        self.assertEqual(allowed_write.status_code, 200)
        self.assertEqual(allowed_write.json()["admin"], "CafeAdmin")

    def test_cors_preflight_allows_csrf_header_only_for_trusted_origins(self) -> None:
        trusted_preflight = self.client.options(
            "/api/v1/admin/auth/logout",
            headers={
                "Origin": TRUSTED_ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": CSRF_HEADER_NAME,
            },
        )
        self.assertEqual(trusted_preflight.status_code, 200)
        self.assertEqual(
            trusted_preflight.headers.get("access-control-allow-origin"),
            TRUSTED_ORIGIN,
        )
        self.assertEqual(
            trusted_preflight.headers.get("access-control-allow-credentials"),
            "true",
        )
        self.assertIn(
            CSRF_HEADER_NAME.lower(),
            trusted_preflight.headers.get(
                "access-control-allow-headers", ""
            ).lower(),
        )

        untrusted_preflight = self.client.options(
            "/api/v1/admin/auth/logout",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": CSRF_HEADER_NAME,
            },
        )
        self.assertEqual(untrusted_preflight.status_code, 400)
        self.assertNotIn(
            "access-control-allow-origin", untrusted_preflight.headers
        )

    def test_logout_and_me_database_failure_do_not_falsely_succeed_or_leak(
        self,
    ) -> None:
        login_resp = self.client.post(
            "/api/v1/admin/auth/login",
            headers={"Origin": TRUSTED_ORIGIN},
            json={"username": "CafeAdmin", "password": VALID_PASSWORD},
        )
        self.assertEqual(login_resp.status_code, 200)

        sensitive_db_error = psycopg.OperationalError(
            "db failure on db.secret.internal password=TopSecretDBPass"
        )

        with patch.object(
            repository,
            "revoke_admin_session_by_token_hash",
            side_effect=sensitive_db_error,
        ):
            with self.assertLogs(
                "backend.modules.auth.router", level="ERROR"
            ) as captured:
                logout_resp = self.client.post(
                    "/api/v1/admin/auth/logout",
                    headers={"Origin": TRUSTED_ORIGIN, CSRF_HEADER_NAME: "1"},
                )

        self.assertEqual(logout_resp.status_code, 503)
        self.assertEqual(logout_resp.headers.get("cache-control"), "no-store")
        self.assertNotIn("set-cookie", logout_resp.headers)
        self.assertNotIn("TopSecretDBPass", logout_resp.text)
        self.assertNotIn("TopSecretDBPass", "\n".join(captured.output))

        with patch.object(
            repository,
            "get_admin_session_by_token_hash",
            side_effect=sensitive_db_error,
        ):
            me_resp = self.client.get("/api/v1/admin/auth/me")

        self.assertEqual(me_resp.status_code, 503)
        self.assertEqual(me_resp.headers.get("cache-control"), "no-store")
        self.assertNotIn("TopSecretDBPass", me_resp.text)


class RepositoryAndProvisioningUnitTests(unittest.TestCase):
    """Unit tests for parameterized SQL repository queries and manual create_admin script."""

    def test_repository_uses_fully_qualified_tables_and_parameterized_sql(self) -> None:
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None

        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        @contextmanager
        def fake_get_db_connection():
            yield mock_conn

        with patch.object(
            repository, "get_db_connection", side_effect=fake_get_db_connection
        ):
            result = repository.get_admin_by_username("CafeAdmin")
            self.assertIsNone(result)

            executed_sql, executed_params = mock_cursor.execute.call_args[0]
            self.assertIn("FROM app_auth.admins", executed_sql)
            self.assertIn("lower(username) = lower(%s)", executed_sql)
            self.assertEqual(executed_params, ("CafeAdmin",))

    def test_password_hashing_uses_argon2id(self) -> None:
        hashed = hash_password(VALID_PASSWORD)
        self.assertTrue(hashed.startswith("$argon2id$"))
        self.assertTrue(verify_password(VALID_PASSWORD, hashed))
        self.assertFalse(verify_password(WRONG_PASSWORD, hashed))

    def test_create_admin_script_validation_and_provisioning_without_live_db(self) -> None:
        # Reject short passwords (<8 chars) without echoing password
        short_secret = "Short1!"
        with self.assertRaises(ValueError) as ctx:
            create_admin_script.validate_admin_password(
                short_secret, username="new_admin"
            )
        self.assertNotIn(short_secret, str(ctx.exception))

        # Successful interactive provisioning against mocked repository
        now = datetime.now(timezone.utc)
        created_record = repository.AdminRecord(
            id=uuid4(),
            username="first_admin",
            password_hash="$argon2id$mocked",
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        prompts = iter([VALID_PASSWORD, VALID_PASSWORD])
        stdout_buf = io.StringIO()

        with (
            patch.object(repository, "get_admin_by_username", return_value=None),
            patch.object(
                repository, "create_admin", return_value=created_record
            ) as mock_create,
            patch("sys.stdout", stdout_buf),
        ):
            exit_code = create_admin_script.provision_admin_interactive(
                initial_username="first_admin",
                password_fn=lambda _prompt: next(prompts),
            )

        self.assertEqual(exit_code, 0)
        mock_create.assert_called_once()
        passed_hash = mock_create.call_args.kwargs["password_hash"]
        self.assertTrue(passed_hash.startswith("$argon2id$"))
        self.assertNotEqual(passed_hash, VALID_PASSWORD)
        self.assertNotIn(VALID_PASSWORD, stdout_buf.getvalue())

    def test_repository_create_admin_handles_unique_violation_safely(self) -> None:
        from backend.core.exceptions import DuplicateAdminUsernameError

        mock_cursor = MagicMock()
        mock_cursor.execute.side_effect = psycopg.errors.UniqueViolation(
            "duplicate key value violates unique constraint"
        )
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        @contextmanager
        def fake_get_db_connection():
            yield mock_conn

        with patch.object(
            repository, "get_db_connection", side_effect=fake_get_db_connection
        ):
            with self.assertRaises(DuplicateAdminUsernameError):
                repository.create_admin(
                    username="first_admin",
                    password_hash="$argon2id$mocked",
                )

    def test_repository_revoke_session_uses_parameterized_update_without_delete(
        self,
    ) -> None:
        mock_cursor = MagicMock()
        mock_cursor.rowcount = 1
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        @contextmanager
        def fake_get_db_connection():
            yield mock_conn

        sample_hash = hash_session_token("sample-session-token")
        with patch.object(
            repository, "get_db_connection", side_effect=fake_get_db_connection
        ):
            revoked = repository.revoke_admin_session_by_token_hash(sample_hash)

        self.assertTrue(revoked)
        executed_sql, executed_params = mock_cursor.execute.call_args[0]
        self.assertIn("UPDATE app_auth.admin_sessions", executed_sql)
        self.assertIn("SET revoked_at", executed_sql)
        self.assertIn("NOW()", executed_sql)
        self.assertIn("WHERE token_hash = %s", executed_sql)
        self.assertIn("revoked_at IS NULL", executed_sql)
        self.assertNotIn("DELETE", executed_sql.upper())
        self.assertEqual(executed_params, (sample_hash,))


if __name__ == "__main__":
    unittest.main()
