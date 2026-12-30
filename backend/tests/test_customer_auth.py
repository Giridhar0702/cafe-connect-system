"""Automated test suite for customer MiniMoth OTP authentication and sessions.

All MiniMoth HTTP calls and PostgreSQL repository operations are mocked/in-memory:
no real OTP messages are sent, no paid API credits are consumed, and no records
are written to the live Supabase PostgreSQL database.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import os
import re
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import httpx
import psycopg

from backend.core import config
from backend.core.config import CustomerAuthConfig, load_customer_auth_config
from backend.core.exceptions import (
    OtpProviderError,
    OtpVerificationFailedError,
)
from backend.core.security import hash_session_token
from backend.integrations import minimoth
from backend.main import create_app
from backend.modules.auth import repository as admin_repository
from backend.modules.auth.router import CSRF_HEADER_NAME
from backend.modules.customer_auth import repository
from backend.modules.customer_auth.router import (
    otp_send_ip_rate_limiter,
    otp_status_rate_limiter,
    otp_verify_rate_limiter,
)
from backend.modules.customer_auth.schemas import normalize_indian_mobile_number

TRUSTED_ORIGIN = "http://localhost:5173"
UNTRUSTED_ORIGIN = "https://evil.example"
TEST_API_KEY = "mm_test_fake_secret_key_for_unit_tests"
LIVE_API_KEY = "mm_live_fake_secret_key_for_unit_tests"
CSRF_HEADERS = {
    "Origin": TRUSTED_ORIGIN,
    CSRF_HEADER_NAME: "1",
}


class FakeConn:
    """Minimal fake psycopg.Connection supporting explicit commit/rollback tracking."""

    def __init__(self, db: "FakeCustomerAuthDB") -> None:
        self.db = db
        self.commit_count = 0
        self.rollback_count = 0
        self.closed = False

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1


class FakeCustomerAuthDB:
    """In-memory backing store simulating app_auth customer tables."""

    def __init__(self) -> None:
        self.customers: dict[UUID, repository.CustomerRecord] = {}
        self.challenges: dict[UUID, repository.OtpChallengeRecord] = {}
        self.sessions_by_hash: dict[str, repository.CustomerSessionRecord] = {}
        self.advisory_locks: list[str] = []
        self.conns: list[FakeConn] = []

    @contextmanager
    def get_db_connection(self):
        conn = FakeConn(self)
        self.conns.append(conn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.closed = True

    def acquire_mobile_otp_lock(self, conn: FakeConn, mobile_number: str) -> None:
        self.advisory_locks.append(mobile_number)

    def list_recent_otp_challenge_timestamps_on_conn(
        self, conn: FakeConn, mobile_number: str, *, since: datetime
    ) -> list[datetime]:
        return sorted(
            [
                ch.created_at
                for ch in self.challenges.values()
                if ch.mobile_number == mobile_number and ch.created_at >= since
            ],
            reverse=True,
        )

    def invalidate_pending_otp_challenges_on_conn(
        self, conn: FakeConn, mobile_number: str
    ) -> int:
        count = 0
        now = datetime.now(timezone.utc)
        for ch_id, ch in list(self.challenges.items()):
            if (
                ch.mobile_number == mobile_number
                and ch.consumed_at is None
                and ch.invalidated_at is None
            ):
                inv_at = max(now, ch.created_at)
                self.challenges[ch_id] = repository.OtpChallengeRecord(
                    **{**ch.__dict__, "invalidated_at": inv_at}
                )
                count += 1
        return count

    def create_otp_challenge_on_conn(
        self,
        conn: FakeConn,
        *,
        mobile_number: str,
        provider: str,
        provider_otp_id: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> repository.OtpChallengeRecord:
        record = repository.OtpChallengeRecord(
            id=uuid4(),
            mobile_number=mobile_number,
            provider=provider,
            provider_otp_id=provider_otp_id,
            delivery_channel=None,
            delivery_status=None,
            delivered_at=None,
            attempt_count=0,
            created_at=created_at,
            expires_at=expires_at,
            consumed_at=None,
            invalidated_at=None,
        )
        self.challenges[record.id] = record
        return record

    def get_otp_challenge_by_id(
        self, challenge_id: UUID
    ) -> repository.OtpChallengeRecord | None:
        return self.challenges.get(challenge_id)

    def get_otp_challenge_by_id_on_conn(
        self, conn: FakeConn, challenge_id: UUID, *, for_update: bool = False
    ) -> repository.OtpChallengeRecord | None:
        return self.challenges.get(challenge_id)

    def update_otp_delivery_status(
        self,
        challenge_id: UUID,
        *,
        delivery_channel: str | None,
        delivery_status: str | None,
        delivered_at: datetime | None,
    ) -> repository.OtpChallengeRecord | None:
        ch = self.challenges.get(challenge_id)
        if ch is None:
            return None
        updated = repository.OtpChallengeRecord(
            **{
                **ch.__dict__,
                "delivery_channel": delivery_channel,
                "delivery_status": delivery_status,
                "delivered_at": delivered_at,
            }
        )
        self.challenges[challenge_id] = updated
        return updated

    def increment_otp_attempt_count_on_conn(
        self, conn: FakeConn, challenge_id: UUID
    ) -> int | None:
        ch = self.challenges.get(challenge_id)
        if ch is None:
            return None
        new_count = ch.attempt_count + 1
        self.challenges[challenge_id] = repository.OtpChallengeRecord(
            **{**ch.__dict__, "attempt_count": new_count}
        )
        return new_count

    def invalidate_otp_challenge_by_id_on_conn(
        self, conn: FakeConn, challenge_id: UUID
    ) -> bool:
        ch = self.challenges.get(challenge_id)
        if ch is None or ch.consumed_at is not None or ch.invalidated_at is not None:
            return False
        inv_at = max(datetime.now(timezone.utc), ch.created_at)
        self.challenges[challenge_id] = repository.OtpChallengeRecord(
            **{**ch.__dict__, "invalidated_at": inv_at}
        )
        return True

    def consume_otp_challenge_on_conn(
        self, conn: FakeConn, challenge_id: UUID
    ) -> bool:
        ch = self.challenges.get(challenge_id)
        if ch is None or ch.consumed_at is not None or ch.invalidated_at is not None:
            return False
        consumed_at = max(datetime.now(timezone.utc), ch.created_at)
        if ch.expires_at <= consumed_at:
            return False
        self.challenges[challenge_id] = repository.OtpChallengeRecord(
            **{**ch.__dict__, "consumed_at": consumed_at}
        )
        return True

    def get_customer_by_mobile_on_conn(
        self, conn: FakeConn, mobile_number: str, *, for_update: bool = False
    ) -> repository.CustomerRecord | None:
        for cust in self.customers.values():
            if cust.mobile_number == mobile_number:
                return cust
        return None

    def upsert_verified_customer_on_conn(
        self, conn: FakeConn, *, mobile_number: str, verified_at: datetime
    ) -> repository.CustomerRecord:
        existing = self.get_customer_by_mobile_on_conn(conn, mobile_number)
        if existing is not None:
            updated = repository.CustomerRecord(
                **{
                    **existing.__dict__,
                    "phone_verified_at": verified_at,
                    "updated_at": verified_at,
                }
            )
            self.customers[existing.id] = updated
            return updated
        created = repository.CustomerRecord(
            id=uuid4(),
            mobile_number=mobile_number,
            full_name=None,
            is_active=True,
            phone_verified_at=verified_at,
            created_at=verified_at,
            updated_at=verified_at,
        )
        self.customers[created.id] = created
        return created

    def get_customer_by_id_on_conn(
        self, conn: FakeConn, customer_id: UUID, *, for_update: bool = False
    ) -> repository.CustomerRecord | None:
        return self.customers.get(customer_id)

    def complete_customer_profile_on_conn(
        self, conn: FakeConn, *, customer_id: UUID, full_name: str
    ) -> repository.CustomerRecord | None:
        cust = self.customers.get(customer_id)
        if cust is None or cust.full_name is not None or not cust.is_active:
            return None
        updated = repository.CustomerRecord(
            **{
                **cust.__dict__,
                "full_name": full_name,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self.customers[customer_id] = updated
        return updated

    def update_customer_full_name(
        self, *, customer_id: UUID, full_name: str
    ) -> repository.CustomerRecord | None:
        cust = self.customers.get(customer_id)
        if cust is None or cust.full_name is None or not cust.is_active:
            return None
        updated = repository.CustomerRecord(
            **{
                **cust.__dict__,
                "full_name": full_name,
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self.customers[customer_id] = updated
        return updated

    def create_customer_session_on_conn(
        self,
        conn: FakeConn,
        *,
        customer_id: UUID,
        token_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> repository.CustomerSessionRecord:
        record = repository.CustomerSessionRecord(
            id=uuid4(),
            customer_id=customer_id,
            token_hash=token_hash,
            created_at=created_at,
            expires_at=expires_at,
            revoked_at=None,
        )
        self.sessions_by_hash[token_hash] = record
        return record

    def revoke_customer_session_by_id_on_conn(
        self, conn: FakeConn, session_id: UUID
    ) -> bool:
        now = datetime.now(timezone.utc)
        for token_hash, sess in list(self.sessions_by_hash.items()):
            if sess.id == session_id and sess.revoked_at is None:
                self.sessions_by_hash[token_hash] = repository.CustomerSessionRecord(
                    **{**sess.__dict__, "revoked_at": max(now, sess.created_at)}
                )
                return True
        return False

    def get_customer_session_by_token_hash(
        self, token_hash: str
    ) -> repository.CustomerSessionWithCustomerRecord | None:
        sess = self.sessions_by_hash.get(token_hash)
        if sess is None:
            return None
        cust = self.customers.get(sess.customer_id)
        if cust is None:
            return None
        return repository.CustomerSessionWithCustomerRecord(
            session_id=sess.id,
            customer_id=cust.id,
            created_at=sess.created_at,
            expires_at=sess.expires_at,
            revoked_at=sess.revoked_at,
            customer_mobile_number=cust.mobile_number,
            customer_full_name=cust.full_name,
            customer_is_active=cust.is_active,
            customer_phone_verified_at=cust.phone_verified_at,
        )

    def revoke_customer_session_by_token_hash(self, token_hash: str) -> bool:
        sess = self.sessions_by_hash.get(token_hash)
        if sess is None or sess.revoked_at is not None:
            return False
        now = datetime.now(timezone.utc)
        self.sessions_by_hash[token_hash] = repository.CustomerSessionRecord(
            **{**sess.__dict__, "revoked_at": max(now, sess.created_at)}
        )
        return True

    def add_customer(
        self,
        *,
        mobile_number: str,
        full_name: str | None,
        is_active: bool = True,
    ) -> repository.CustomerRecord:
        now = datetime.now(timezone.utc)
        record = repository.CustomerRecord(
            id=uuid4(),
            mobile_number=mobile_number,
            full_name=full_name,
            is_active=is_active,
            phone_verified_at=now,
            created_at=now,
            updated_at=now,
        )
        self.customers[record.id] = record
        return record


def _build_test_config(
    *,
    app_env: str = "development",
    api_key: str = TEST_API_KEY,
    mode: str = "test",
    cookie_secure: bool = False,
    cooldown: int = 60,
    max_attempts: int = 5,
    max_sends: int = 3,
) -> CustomerAuthConfig:
    return CustomerAuthConfig(
        app_env=app_env,
        minimoth_api_key=api_key,
        minimoth_mode=mode,
        minimoth_request_timeout=30,
        session_lifetime_days=30,
        onboarding_session_minutes=15,
        cookie_secure=cookie_secure,
        otp_resend_cooldown_seconds=cooldown,
        otp_max_verify_attempts=max_attempts,
        otp_max_sends_per_10_minutes=max_sends,
    )


def _extract_cookie_token(set_cookie_header: str, name: str = "customer_session") -> str:
    match = re.search(rf"{re.escape(name)}=([^;]+)", set_cookie_header)
    if not match:
        raise AssertionError(f"Cookie {name} not found in header: {set_cookie_header}")
    return match.group(1)


class CustomerAuthConfigAndValidationTests(unittest.TestCase):
    def test_mobile_number_normalization_accepts_valid_indian_formats(self) -> None:
        self.assertEqual(normalize_indian_mobile_number("9876543210"), "+919876543210")
        self.assertEqual(
            normalize_indian_mobile_number("+919876543210"), "+919876543210"
        )
        self.assertEqual(
            normalize_indian_mobile_number("  6384021234  "), "+916384021234"
        )

    def test_mobile_number_normalization_rejects_invalid_and_integers(self) -> None:
        invalid_values = [
            9876543210,  # integer rejected
            "",
            "   ",
            "5876543210",  # starts with 5
            "0123456789",
            "987654321",  # 9 digits
            "98765432100",  # 11 digits
            "+19876543210",  # non-Indian prefix
            "+91 98765 43210",
            "98765abcde",
        ]
        for bad in invalid_values:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    normalize_indian_mobile_number(bad)

    def test_production_config_fails_safely_for_missing_or_test_credentials(self) -> None:
        base_env = {
            "APP_ENV": "production",
            "MINIMOTH_MODE": "live",
            "MINIMOTH_API_KEY": LIVE_API_KEY,
            "CUSTOMER_COOKIE_SECURE": "true",
        }
        with patch.dict(os.environ, base_env, clear=False):
            cfg = load_customer_auth_config()
            self.assertEqual(cfg.app_env, "production")
            self.assertNotIn(LIVE_API_KEY, repr(cfg))

        for bad_override in [
            {"MINIMOTH_API_KEY": ""},
            {"MINIMOTH_MODE": "test"},
            {"MINIMOTH_API_KEY": TEST_API_KEY},
            {"CUSTOMER_COOKIE_SECURE": "false"},
        ]:
            with self.subTest(bad_override=bad_override):
                with patch.dict(
                    os.environ, {**base_env, **bad_override}, clear=False
                ):
                    with self.assertRaises(ValueError):
                        load_customer_auth_config()


class MiniMothIntegrationUnitTests(unittest.TestCase):
    def _mock_http_client(
        self, *, post_side_effect=None, get_side_effect=None
    ) -> tuple[MagicMock, MagicMock]:
        client_instance = MagicMock()
        if post_side_effect is not None:
            client_instance.post.side_effect = post_side_effect
        if get_side_effect is not None:
            client_instance.get.side_effect = get_side_effect
        ctx_manager = MagicMock()
        ctx_manager.__enter__.return_value = client_instance
        ctx_manager.__exit__.return_value = False
        return ctx_manager, client_instance

    def test_send_otp_parses_response_and_handles_sandbox_fallback_only_in_dev(self) -> None:
        future_iso = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        ok_resp = httpx.Response(
            200,
            json={"message": "OTP sent", "otp_id": "mm-otp-123", "expires_at": future_iso},
        )
        ctx, client = self._mock_http_client(post_side_effect=[ok_resp])
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx):
            result = minimoth.send_otp("+919876543210", cfg=_build_test_config())
        self.assertEqual(result.otp_id, "mm-otp-123")
        self.assertFalse(result.used_sandbox_fallback)
        self.assertEqual(client.post.call_count, 1)

        # Sandbox omits expires_at -> allowed ONLY in dev + test mode
        no_exp_resp = httpx.Response(200, json={"message": "OTP sent", "otp_id": "mm-otp-456"})
        ctx2, _ = self._mock_http_client(post_side_effect=[no_exp_resp])
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx2):
            dev_res = minimoth.send_otp("+919876543210", cfg=_build_test_config())
        self.assertTrue(dev_res.used_sandbox_fallback)

        # Live/production mode missing expires_at -> fails closed
        ctx3, _ = self._mock_http_client(post_side_effect=[no_exp_resp])
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx3):
            with self.assertRaises(OtpProviderError) as prod_err:
                minimoth.send_otp(
                    "+919876543210",
                    cfg=_build_test_config(
                        app_env="production",
                        api_key=LIVE_API_KEY,
                        mode="live",
                        cookie_secure=True,
                    ),
                )
        self.assertTrue(prod_err.exception.is_ambiguous)

    def test_send_otp_timeout_rate_limit_and_error_handling_without_retries(self) -> None:
        # Timeout -> ambiguous 503, single call (no retry)
        ctx_t, client_t = self._mock_http_client(
            post_side_effect=httpx.ReadTimeout("timed out")
        )
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx_t):
            with self.assertRaises(OtpProviderError) as err_t:
                minimoth.send_otp("+919876543210", cfg=_build_test_config())
        self.assertTrue(err_t.exception.is_ambiguous)
        self.assertEqual(client_t.post.call_count, 1)

        # 429 rate limit
        ctx_429, _ = self._mock_http_client(
            post_side_effect=[httpx.Response(429, headers={"Retry-After": "45"})]
        )
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx_429):
            with self.assertRaises(OtpProviderError) as err_429:
                minimoth.send_otp("+919876543210", cfg=_build_test_config())
        self.assertEqual(err_429.exception.status_code, 429)
        self.assertEqual(err_429.exception.retry_after_seconds, 45)
        self.assertFalse(err_429.exception.is_ambiguous)

        # 401/500 do not leak secret error body
        secret_body = f"invalid key {TEST_API_KEY}"
        ctx_401, _ = self._mock_http_client(
            post_side_effect=[httpx.Response(401, text=secret_body)]
        )
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx_401):
            with self.assertRaises(OtpProviderError) as err_401:
                minimoth.send_otp("+919876543210", cfg=_build_test_config())
        self.assertNotIn(TEST_API_KEY, str(err_401.exception))
        self.assertFalse(err_401.exception.is_ambiguous)

    def test_verify_otp_discards_provider_tokens_and_handles_invalid_codes(self) -> None:
        provider_access = "mm_access_token_should_never_leak"
        provider_refresh = "mm_refresh_token_should_never_leak"
        ok_resp = httpx.Response(
            200,
            json={
                "access_token": provider_access,
                "refresh_token": provider_refresh,
                "expires_at": "2030-01-01T00:00:00Z",
            },
        )
        ctx, _ = self._mock_http_client(post_side_effect=[ok_resp])
        with self.assertLogs("backend.integrations.minimoth", level="DEBUG") as _logs:
            logging.getLogger("backend.integrations.minimoth").debug("check")
            with patch(
                "backend.integrations.minimoth._create_http_client",
                return_value=ctx,
            ):
                res = minimoth.verify_otp(
                    "+919876543210", "012345", cfg=_build_test_config()
                )
        self.assertTrue(res.verified)
        joined_logs = " ".join(_logs.output)
        self.assertNotIn(provider_access, joined_logs)
        self.assertNotIn(provider_refresh, joined_logs)
        self.assertNotIn("012345", joined_logs)
        self.assertNotIn(provider_access, repr(res))

        # 400/401/422 -> OtpVerificationFailedError
        ctx_bad, _ = self._mock_http_client(
            post_side_effect=[httpx.Response(401, json={"error": "invalid"})]
        )
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx_bad):
            with self.assertRaises(OtpVerificationFailedError):
                minimoth.verify_otp(
                    "+919876543210", "000000", cfg=_build_test_config()
                )

    def test_get_otp_status_sanitizes_channel_and_status(self) -> None:
        delivered_at = "2026-12-30T15:00:00Z"
        resp = httpx.Response(
            200,
            json={
                "otp_id": "provider-id-secret",
                "channel": "WhatsApp",
                "status": "DELIVERED",
                "delivered_at": delivered_at,
            },
        )
        ctx, _ = self._mock_http_client(get_side_effect=[resp])
        with patch("backend.integrations.minimoth._create_http_client", return_value=ctx):
            status_res = minimoth.get_otp_status(
                "provider-id-secret", cfg=_build_test_config()
            )
        self.assertEqual(status_res.delivery_channel, "whatsapp")
        self.assertEqual(status_res.delivery_status, "delivered")
        self.assertIsNotNone(status_res.delivered_at)


class CustomerAuthAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeCustomerAuthDB()
        self.test_cfg = _build_test_config(cookie_secure=False)
        otp_send_ip_rate_limiter.reset()
        otp_verify_rate_limiter.reset()
        otp_status_rate_limiter.reset()

        self.patches = [
            patch.object(config, "customer_auth_config", self.test_cfg),
            patch(
                "backend.modules.customer_auth.service.get_db_connection",
                self.db.get_db_connection,
            ),
            patch.object(
                repository,
                "acquire_mobile_otp_lock",
                self.db.acquire_mobile_otp_lock,
            ),
            patch.object(
                repository,
                "list_recent_otp_challenge_timestamps_on_conn",
                self.db.list_recent_otp_challenge_timestamps_on_conn,
            ),
            patch.object(
                repository,
                "invalidate_pending_otp_challenges_on_conn",
                self.db.invalidate_pending_otp_challenges_on_conn,
            ),
            patch.object(
                repository,
                "create_otp_challenge_on_conn",
                self.db.create_otp_challenge_on_conn,
            ),
            patch.object(
                repository,
                "get_otp_challenge_by_id",
                self.db.get_otp_challenge_by_id,
            ),
            patch.object(
                repository,
                "get_otp_challenge_by_id_on_conn",
                self.db.get_otp_challenge_by_id_on_conn,
            ),
            patch.object(
                repository,
                "update_otp_delivery_status",
                self.db.update_otp_delivery_status,
            ),
            patch.object(
                repository,
                "increment_otp_attempt_count_on_conn",
                self.db.increment_otp_attempt_count_on_conn,
            ),
            patch.object(
                repository,
                "invalidate_otp_challenge_by_id_on_conn",
                self.db.invalidate_otp_challenge_by_id_on_conn,
            ),
            patch.object(
                repository,
                "consume_otp_challenge_on_conn",
                self.db.consume_otp_challenge_on_conn,
            ),
            patch.object(
                repository,
                "get_customer_by_mobile_on_conn",
                self.db.get_customer_by_mobile_on_conn,
            ),
            patch.object(
                repository,
                "upsert_verified_customer_on_conn",
                self.db.upsert_verified_customer_on_conn,
            ),
            patch.object(
                repository,
                "get_customer_by_id_on_conn",
                self.db.get_customer_by_id_on_conn,
            ),
            patch.object(
                repository,
                "complete_customer_profile_on_conn",
                self.db.complete_customer_profile_on_conn,
            ),
            patch.object(
                repository,
                "update_customer_full_name",
                self.db.update_customer_full_name,
            ),
            patch.object(
                repository,
                "create_customer_session_on_conn",
                self.db.create_customer_session_on_conn,
            ),
            patch.object(
                repository,
                "revoke_customer_session_by_id_on_conn",
                self.db.revoke_customer_session_by_id_on_conn,
            ),
            patch.object(
                repository,
                "get_customer_session_by_token_hash",
                self.db.get_customer_session_by_token_hash,
            ),
            patch.object(
                repository,
                "revoke_customer_session_by_token_hash",
                self.db.revoke_customer_session_by_token_hash,
            ),
        ]
        for p in self.patches:
            p.start()

        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()

    def _send_otp(self, mobile: str = "9876543210", otp_id: str | None = None):
        future_exp = datetime.now(timezone.utc) + timedelta(minutes=5)
        with patch(
            "backend.integrations.minimoth.send_otp",
            return_value=minimoth.MiniMothSendOtpResult(
                otp_id=otp_id or f"mm-{uuid4()}",
                expires_at=future_exp,
            ),
        ):
            return self.client.post(
                "/api/v1/customer/auth/send-otp",
                json={"mobile_number": mobile},
                headers=CSRF_HEADERS,
            )

    def test_send_otp_normalizes_mobile_enforces_cooldown_and_send_limit(self) -> None:
        # Existing customer check: response must be identical to unregistered number
        self.db.add_customer(mobile_number="+919876543210", full_name="Existing User")
        res1 = self._send_otp("9876543210")
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1.headers.get("cache-control"), "no-store")
        body = res1.json()
        self.assertEqual(
            set(body.keys()),
            {"message", "challenge_id", "expires_at", "resend_after_seconds"},
        )
        self.assertNotIn("mm-", res1.text)
        self.assertEqual(body["resend_after_seconds"], 60)

        # Immediate resend hits 60-second cooldown
        res_cooldown = self._send_otp("+919876543210")
        self.assertEqual(res_cooldown.status_code, 429)
        self.assertIn("Retry-After", res_cooldown.headers)

        # Simulate 3 challenges inside 10-minute window with oldest > 60s ago
        self.db.challenges.clear()
        now = datetime.now(timezone.utc)
        for mins_ago in (8, 5, 2):
            ch_id = uuid4()
            self.db.challenges[ch_id] = repository.OtpChallengeRecord(
                id=ch_id,
                mobile_number="+919876543210",
                provider="minimoth",
                provider_otp_id=f"old-{mins_ago}",
                delivery_channel=None,
                delivery_status=None,
                delivered_at=None,
                attempt_count=0,
                created_at=now - timedelta(minutes=mins_ago),
                expires_at=now + timedelta(minutes=5),
                consumed_at=None,
                invalidated_at=now - timedelta(minutes=mins_ago),
            )
        res_limit = self._send_otp("9876543210")
        self.assertEqual(res_limit.status_code, 429)

    def test_send_otp_provider_failure_consistency(self) -> None:
        # First valid challenge
        res1 = self._send_otp("9876543210")
        ch1_id = UUID(res1.json()["challenge_id"])
        # Age challenge past cooldown
        ch1 = self.db.challenges[ch1_id]
        self.db.challenges[ch1_id] = repository.OtpChallengeRecord(
            **{
                **ch1.__dict__,
                "created_at": datetime.now(timezone.utc) - timedelta(seconds=90),
            }
        )

        # Non-ambiguous provider error preserves previous pending challenge
        with patch(
            "backend.integrations.minimoth.send_otp",
            side_effect=OtpProviderError(
                "Too many requests", status_code=429, is_ambiguous=False
            ),
        ):
            r_non_amb = self.client.post(
                "/api/v1/customer/auth/send-otp",
                json={"mobile_number": "9876543210"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(r_non_amb.status_code, 429)
        self.assertIsNone(self.db.challenges[ch1_id].invalidated_at)

        # Ambiguous provider failure invalidates prior challenge (fail closed)
        with patch(
            "backend.integrations.minimoth.send_otp",
            side_effect=OtpProviderError(
                "OTP service timed out.", status_code=503, is_ambiguous=True
            ),
        ):
            r_amb = self.client.post(
                "/api/v1/customer/auth/send-otp",
                json={"mobile_number": "9876543210"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(r_amb.status_code, 503)
        self.assertIsNotNone(self.db.challenges[ch1_id].invalidated_at)

    def test_otp_status_updates_db_and_hides_provider_id_and_mobile(self) -> None:
        res_send = self._send_otp("9876543210", otp_id="secret-provider-otp-id")
        ch_id = res_send.json()["challenge_id"]
        delivered_ts = datetime.now(timezone.utc)

        with patch(
            "backend.integrations.minimoth.get_otp_status",
            return_value=minimoth.MiniMothOtpStatusResult(
                delivery_channel="whatsapp",
                delivery_status="delivered",
                delivered_at=delivered_ts,
            ),
        ):
            res_status = self.client.get(
                f"/api/v1/customer/auth/otp-status/{ch_id}"
            )

        self.assertEqual(res_status.status_code, 200)
        self.assertEqual(res_status.headers.get("cache-control"), "no-store")
        self.assertNotIn("secret-provider-otp-id", res_status.text)
        self.assertNotIn("9876543210", res_status.text)
        body = res_status.json()
        self.assertEqual(body["delivery_channel"], "whatsapp")
        self.assertEqual(body["delivery_status"], "delivered")
        # Delivery status never marks challenge consumed or creates a session
        self.assertIsNone(self.db.challenges[UUID(ch_id)].consumed_at)
        self.assertEqual(len(self.db.sessions_by_hash), 0)

    def test_full_new_customer_onboarding_profile_edit_and_logout_flow(self) -> None:
        # 1. Send OTP
        res_send = self._send_otp("9876543210")
        ch_id = res_send.json()["challenge_id"]

        # Integer OTP rejected without echoing submitted code
        res_int = self.client.post(
            "/api/v1/customer/auth/verify-otp",
            json={"challenge_id": ch_id, "code": 123456},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_int.status_code, 422)
        self.assertNotIn("123456", res_int.text)

        # 2. Verify OTP with leading-zero string code "012345"
        with patch(
            "backend.integrations.minimoth.verify_otp",
            return_value=minimoth.MiniMothVerifyOtpResult(verified=True),
        ) as mock_verify:
            res_verify = self.client.post(
                "/api/v1/customer/auth/verify-otp",
                json={"challenge_id": ch_id, "code": "012345"},
                headers=CSRF_HEADERS,
            )
        mock_verify.assert_called_once()
        # Leading zero preserved and mobile came from stored challenge
        self.assertEqual(mock_verify.call_args.args, ("+919876543210", "012345"))
        self.assertEqual(res_verify.status_code, 200)
        verify_body = res_verify.json()
        self.assertEqual(verify_body["message"], "Mobile number verified")
        self.assertFalse(verify_body["profile_completed"])
        self.assertIsNone(verify_body["customer"]["full_name"])
        self.assertEqual(verify_body["customer"]["mobile_number"], "+919876543210")

        set_cookie = res_verify.headers.get("set-cookie", "")
        self.assertIn("customer_session=", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=lax", set_cookie)
        self.assertIn("Path=/api/v1", set_cookie)
        onboarding_token = _extract_cookie_token(set_cookie)
        onboarding_hash = hash_session_token(onboarding_token)
        # Raw token is never stored in DB
        self.assertNotIn(onboarding_token, self.db.sessions_by_hash)
        self.assertIn(onboarding_hash, self.db.sessions_by_hash)
        # Onboarding session lifetime is ~15 minutes
        onb_session = self.db.sessions_by_hash[onboarding_hash]
        self.assertAlmostEqual(
            (onb_session.expires_at - onb_session.created_at).total_seconds(),
            15 * 60,
            delta=5,
        )

        # OTP replay rejected
        res_replay = self.client.post(
            "/api/v1/customer/auth/verify-otp",
            json={"challenge_id": ch_id, "code": "012345"},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_replay.status_code, 401)

        # 3. GET /me allows incomplete onboarding customer
        res_me = self.client.get("/api/v1/customer/auth/me")
        self.assertEqual(res_me.status_code, 200)
        self.assertFalse(res_me.json()["customer"]["profile_completed"])
        self.assertTrue(res_me.json()["customer"]["phone_verified"])

        # PATCH /profile requires completed customer (403 for onboarding session)
        res_patch_early = self.client.patch(
            "/api/v1/customer/profile",
            json={"full_name": "Too Early"},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_patch_early.status_code, 403)

        # 4. Complete profile rejects extra fields (mobile_number / id) and empty name
        self.assertEqual(
            self.client.post(
                "/api/v1/customer/auth/complete-profile",
                json={"full_name": "   "},
                headers=CSRF_HEADERS,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/customer/auth/complete-profile",
                json={"full_name": "A" * 101},
                headers=CSRF_HEADERS,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/customer/auth/complete-profile",
                json={"full_name": "Giridhar", "mobile_number": "+919111111111"},
                headers=CSRF_HEADERS,
            ).status_code,
            422,
        )

        # Valid complete-profile trims name, revokes onboarding session, rotates to 30-day session
        res_complete = self.client.post(
            "/api/v1/customer/auth/complete-profile",
            json={"full_name": "  Giridhar Kumar  "},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_complete.status_code, 200)
        self.assertTrue(res_complete.json()["profile_completed"])
        self.assertEqual(res_complete.json()["customer"]["full_name"], "Giridhar Kumar")
        self.assertIsNotNone(self.db.sessions_by_hash[onboarding_hash].revoked_at)

        new_token = _extract_cookie_token(res_complete.headers.get("set-cookie", ""))
        self.assertNotEqual(new_token, onboarding_token)
        new_session = self.db.sessions_by_hash[hash_session_token(new_token)]
        self.assertAlmostEqual(
            (new_session.expires_at - new_session.created_at).total_seconds(),
            30 * 86400,
            delta=5,
        )

        # Calling complete-profile again on completed account returns 409
        res_complete_again = self.client.post(
            "/api/v1/customer/auth/complete-profile",
            json={"full_name": "Overwrite Attempt"},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_complete_again.status_code, 409)

        # 5. PATCH /profile updates full name and rejects mobile_number changes
        res_bad_patch = self.client.patch(
            "/api/v1/customer/profile",
            json={"full_name": "New Name", "mobile_number": "+919000000000"},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_bad_patch.status_code, 422)

        res_patch = self.client.patch(
            "/api/v1/customer/profile",
            json={"full_name": "  Giridhar K  "},
            headers=CSRF_HEADERS,
        )
        self.assertEqual(res_patch.status_code, 200)
        self.assertEqual(res_patch.json()["customer"]["full_name"], "Giridhar K")
        self.assertEqual(
            res_patch.json()["customer"]["mobile_number"], "+919876543210"
        )

        # 6. Logout revokes session, clears cookie, returns 204, and is idempotent
        res_logout = self.client.post(
            "/api/v1/customer/auth/logout", headers=CSRF_HEADERS
        )
        self.assertEqual(res_logout.status_code, 204)
        self.assertIsNotNone(
            self.db.sessions_by_hash[hash_session_token(new_token)].revoked_at
        )
        self.assertEqual(self.client.get("/api/v1/customer/auth/me").status_code, 401)
        # Idempotent second logout
        res_logout2 = self.client.post(
            "/api/v1/customer/auth/logout", headers=CSRF_HEADERS
        )
        self.assertEqual(res_logout2.status_code, 204)

    def test_returning_customer_and_incomplete_customer_login_without_duplicates(self) -> None:
        existing = self.db.add_customer(
            mobile_number="+919876543210", full_name="Kavitha R"
        )
        res_send = self._send_otp("9876543210")
        ch_id = res_send.json()["challenge_id"]
        with patch(
            "backend.integrations.minimoth.verify_otp",
            return_value=minimoth.MiniMothVerifyOtpResult(verified=True),
        ):
            res_verify = self.client.post(
                "/api/v1/customer/auth/verify-otp",
                json={"challenge_id": ch_id, "code": "654321"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(res_verify.status_code, 200)
        self.assertEqual(res_verify.json()["message"], "Login successful")
        self.assertTrue(res_verify.json()["profile_completed"])
        self.assertEqual(res_verify.json()["customer"]["id"], str(existing.id))
        self.assertEqual(res_verify.json()["customer"]["full_name"], "Kavitha R")
        self.assertEqual(len(self.db.customers), 1)

        # Incomplete returning customer gets profile_completed=False again without duplicate row
        incomplete = self.db.add_customer(
            mobile_number="+919123456789", full_name=None
        )
        res_send2 = self._send_otp("9123456789")
        ch2_id = res_send2.json()["challenge_id"]
        with patch(
            "backend.integrations.minimoth.verify_otp",
            return_value=minimoth.MiniMothVerifyOtpResult(verified=True),
        ):
            res_verify2 = self.client.post(
                "/api/v1/customer/auth/verify-otp",
                json={"challenge_id": ch2_id, "code": "111222"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(res_verify2.status_code, 200)
        self.assertFalse(res_verify2.json()["profile_completed"])
        self.assertEqual(res_verify2.json()["customer"]["id"], str(incomplete.id))
        self.assertEqual(len(self.db.customers), 2)

    def test_wrong_otp_attempts_persist_and_enforce_max_attempts(self) -> None:
        res_send = self._send_otp("9876543210")
        ch_id = UUID(res_send.json()["challenge_id"])

        with patch(
            "backend.integrations.minimoth.verify_otp",
            side_effect=OtpVerificationFailedError(),
        ):
            for attempt in range(1, 5):
                r = self.client.post(
                    "/api/v1/customer/auth/verify-otp",
                    json={"challenge_id": str(ch_id), "code": "000000"},
                    headers=CSRF_HEADERS,
                )
                self.assertEqual(r.status_code, 401)
                self.assertEqual(self.db.challenges[ch_id].attempt_count, attempt)
                # Explicit commit happened even though auth error was raised
                self.assertGreaterEqual(self.db.conns[-1].commit_count, 1)

            # 5th failed attempt hits max attempts -> 429 and challenge invalidated
            r5 = self.client.post(
                "/api/v1/customer/auth/verify-otp",
                json={"challenge_id": str(ch_id), "code": "000000"},
                headers=CSRF_HEADERS,
            )
            self.assertEqual(r5.status_code, 429)
            self.assertEqual(self.db.challenges[ch_id].attempt_count, 5)
            self.assertIsNotNone(self.db.challenges[ch_id].invalidated_at)

    def test_disabled_customer_rejected_without_issuing_session(self) -> None:
        self.db.add_customer(
            mobile_number="+919876543210", full_name="Blocked User", is_active=False
        )
        res_send = self._send_otp("9876543210")
        ch_id = res_send.json()["challenge_id"]
        with patch(
            "backend.integrations.minimoth.verify_otp",
            return_value=minimoth.MiniMothVerifyOtpResult(verified=True),
        ):
            res_verify = self.client.post(
                "/api/v1/customer/auth/verify-otp",
                json={"challenge_id": ch_id, "code": "123456"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(res_verify.status_code, 401)
        self.assertNotIn("set-cookie", res_verify.headers)
        self.assertEqual(len(self.db.sessions_by_hash), 0)
        # Challenge consumed so it cannot be replayed
        self.assertIsNotNone(self.db.challenges[UUID(ch_id)].consumed_at)

    def test_csrf_protection_and_admin_customer_session_isolation(self) -> None:
        # Missing CSRF header or untrusted origin rejected on state-changing endpoints
        for endpoint, payload in [
            ("/api/v1/customer/auth/send-otp", {"mobile_number": "9876543210"}),
            (
                "/api/v1/customer/auth/verify-otp",
                {"challenge_id": str(uuid4()), "code": "123456"},
            ),
            ("/api/v1/customer/auth/complete-profile", {"full_name": "Test"}),
            ("/api/v1/customer/auth/logout", {}),
        ]:
            with self.subTest(endpoint=endpoint):
                self.assertEqual(
                    self.client.post(
                        endpoint, json=payload, headers={"Origin": TRUSTED_ORIGIN}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        endpoint,
                        json=payload,
                        headers={"Origin": UNTRUSTED_ORIGIN, CSRF_HEADER_NAME: "1"},
                    ).status_code,
                    403,
                )

        # Admin session cookie cannot authenticate customer endpoints
        with patch.object(
            admin_repository, "get_admin_session_by_token_hash", return_value=None
        ):
            r_admin_on_cust = self.client.get(
                "/api/v1/customer/auth/me",
                cookies={"admin_session": "fake-admin-token"},
            )
            self.assertEqual(r_admin_on_cust.status_code, 401)

            # Customer session cookie cannot authenticate admin endpoints
            r_cust_on_admin = self.client.get(
                "/api/v1/admin/auth/me",
                cookies={"customer_session": "fake-customer-token"},
            )
            self.assertEqual(r_cust_on_admin.status_code, 401)

    def test_database_failure_returns_503_without_cookie_or_secret_leak(self) -> None:
        res_send = self._send_otp("9876543210")
        ch_id = res_send.json()["challenge_id"]

        with (
            patch(
                "backend.integrations.minimoth.verify_otp",
                return_value=minimoth.MiniMothVerifyOtpResult(verified=True),
            ),
            patch.object(
                repository,
                "upsert_verified_customer_on_conn",
                side_effect=psycopg.OperationalError("secret_db_password_leak"),
            ),
        ):
            res_verify = self.client.post(
                "/api/v1/customer/auth/verify-otp",
                json={"challenge_id": ch_id, "code": "123456"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(res_verify.status_code, 503)
        self.assertNotIn("set-cookie", res_verify.headers)
        self.assertNotIn("secret_db_password_leak", res_verify.text)

        # Logout DB failure must return 503 and NOT falsely return 204
        with patch.object(
            repository,
            "revoke_customer_session_by_token_hash",
            side_effect=psycopg.OperationalError("db down"),
        ):
            res_logout = self.client.post(
                "/api/v1/customer/auth/logout",
                cookies={"customer_session": "some-token"},
                headers=CSRF_HEADERS,
            )
        self.assertEqual(res_logout.status_code, 503)


class CustomerAuthRepositorySQLTests(unittest.TestCase):
    def test_repository_uses_advisory_lock_parameterized_sql_and_app_auth_tables(self) -> None:
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor.rowcount = 1
        cursor_ctx = MagicMock()
        cursor_ctx.__enter__.return_value = cursor
        cursor_ctx.__exit__.return_value = False
        conn = MagicMock()
        conn.cursor.return_value = cursor_ctx

        repository.acquire_mobile_otp_lock(conn, "+919876543210")
        lock_sql, lock_params = cursor.execute.call_args.args
        self.assertIn("pg_advisory_xact_lock(%s)", lock_sql)
        self.assertIsInstance(lock_params[0], int)

        repository.consume_otp_challenge_on_conn(conn, uuid4())
        consume_sql, _ = cursor.execute.call_args.args
        self.assertIn("app_auth.customer_otp_challenges", consume_sql)
        self.assertIn("GREATEST(NOW(), created_at)", consume_sql)
        self.assertIn("expires_at > GREATEST(NOW(), created_at)", consume_sql)

        conn_ctx = MagicMock()
        conn_ctx.__enter__.return_value = conn
        conn_ctx.__exit__.return_value = False
        with patch(
            "backend.modules.customer_auth.repository.get_db_connection",
            return_value=conn_ctx,
        ):
            repository.revoke_customer_session_by_token_hash("a" * 64)
        revoke_sql, revoke_params = cursor.execute.call_args.args
        self.assertIn("UPDATE app_auth.customer_sessions", revoke_sql)
        self.assertIn("GREATEST(NOW(), created_at)", revoke_sql)
        self.assertEqual(revoke_params, ("a" * 64,))
