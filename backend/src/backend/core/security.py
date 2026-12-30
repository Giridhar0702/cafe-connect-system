"""Cryptographic and abuse-protection utilities for administrator authentication."""

from collections import OrderedDict, deque
import hashlib
import math
import secrets
import threading
import time
from typing import Callable

from pwdlib import PasswordHash
from pwdlib.exceptions import PwdlibError
from pwdlib.hashers.argon2 import Argon2Hasher

from backend.core.exceptions import RateLimitExceededError

SESSION_TOKEN_NUM_BYTES = 32

# Argon2id password hasher (m=65536 KiB, t=3 iterations, p=4 lanes).
_password_hasher = PasswordHash((Argon2Hasher(),))

# Precomputed Argon2id hash of an unguessable random value, verified whenever
# an unknown username is submitted so response timing stays comparable to real accounts.
_DUMMY_PASSWORD_HASH = _password_hasher.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not password:
        raise ValueError("Password must not be empty.")
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    if not password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password, password_hash)
    except (PwdlibError, ValueError, TypeError):
        return False


def verify_dummy_password(password: str) -> None:
    """Run Argon2id verification against a dummy hash to mitigate timing enumeration."""
    _password_hasher.verify(password, _DUMMY_PASSWORD_HASH)


def generate_session_token() -> str:
    """Generate a cryptographically secure random URL-safe session token."""
    return secrets.token_urlsafe(SESSION_TOKEN_NUM_BYTES)


def hash_session_token(raw_token: str) -> str:
    """Return the 64-character lowercase hexadecimal SHA-256 digest of a session token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class BoundedLoginRateLimiter:
    """Thread-safe, memory-bounded sliding-window rate limiter for login attempts.

    NOTE: This in-memory limiter protects a single Python process during local
    development or single-worker deployments. It is NOT shared across multiple
    worker processes or containers; production multi-worker deployments must
    enforce shared or API-gateway rate limiting in addition to this safeguard.
    """

    def __init__(
        self,
        *,
        max_attempts_per_account: int = 5,
        max_attempts_per_ip: int = 20,
        window_seconds: float = 300.0,
        max_keys: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_attempts_per_account = max_attempts_per_account
        self._max_attempts_per_ip = max_attempts_per_ip
        self._window_seconds = window_seconds
        self._max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def _prune_bucket(self, key: str, cutoff: float) -> deque[float] | None:
        bucket = self._buckets.get(key)
        if bucket is None:
            return None
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            del self._buckets[key]
            return None
        return bucket

    def _get_retry_after(self, bucket: deque[float], now: float) -> int:
        oldest = bucket[0]
        remaining = (oldest + self._window_seconds) - now
        return max(1, math.ceil(remaining))

    def _record_key(self, key: str, now: float) -> None:
        bucket = self._buckets.get(key)
        if bucket is not None:
            self._buckets.move_to_end(key)
            bucket.append(now)
            return

        if len(self._buckets) >= self._max_keys:
            cutoff = now - self._window_seconds
            expired_keys = [
                existing_key
                for existing_key, timestamps in self._buckets.items()
                if not timestamps or timestamps[-1] <= cutoff
            ]
            for expired_key in expired_keys:
                del self._buckets[expired_key]

        while len(self._buckets) >= self._max_keys:
            # Evict least-recently-updated key to guarantee bounded memory.
            self._buckets.popitem(last=False)

        self._buckets[key] = deque([now])

    def check_and_record(self, *, client_id: str, username: str) -> None:
        """Check rate limits for client IP and normalized username, recording the attempt."""
        normalized_client = (client_id or "unknown").strip().lower()[:128]
        normalized_user = username.strip().lower()[:100]

        ip_key = f"ip:{normalized_client}"
        account_key = f"acct:{normalized_client}:{normalized_user}"

        with self._lock:
            now = self._clock()
            cutoff = now - self._window_seconds

            ip_bucket = self._prune_bucket(ip_key, cutoff)
            if ip_bucket is not None and len(ip_bucket) >= self._max_attempts_per_ip:
                raise RateLimitExceededError(
                    retry_after_seconds=self._get_retry_after(ip_bucket, now)
                )

            acct_bucket = self._prune_bucket(account_key, cutoff)
            if (
                acct_bucket is not None
                and len(acct_bucket) >= self._max_attempts_per_account
            ):
                raise RateLimitExceededError(
                    retry_after_seconds=self._get_retry_after(acct_bucket, now)
                )

            self._record_key(ip_key, now)
            self._record_key(account_key, now)

    def reset(self) -> None:
        """Clear all tracked attempts (intended for automated tests)."""
        with self._lock:
            self._buckets.clear()

    @property
    def tracked_key_count(self) -> int:
        """Return current number of keys stored in memory."""
        with self._lock:
            return len(self._buckets)


class BoundedSlidingWindowRateLimiter:
    """Thread-safe, memory-bounded generic sliding-window rate limiter.

    NOTE: This in-memory limiter protects a single Python process during local
    development or single-worker deployments. It is NOT shared across multiple
    worker processes or containers; production multi-worker deployments must
    enforce shared or API-gateway rate limiting in addition to this safeguard.
    """

    def __init__(
        self,
        *,
        max_keys: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, tuple[deque[float], float]] = OrderedDict()

    def _prune_bucket(
        self, key: str, now: float, window_seconds: float
    ) -> deque[float] | None:
        entry = self._buckets.get(key)
        if entry is None:
            return None
        bucket, _ = entry
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            del self._buckets[key]
            return None
        return bucket

    def _evict_if_full(self, now: float) -> None:
        if len(self._buckets) < self._max_keys:
            return

        expired_keys = [
            existing_key
            for existing_key, (timestamps, win) in self._buckets.items()
            if not timestamps or timestamps[-1] <= (now - win)
        ]
        for expired_key in expired_keys:
            del self._buckets[expired_key]

        while len(self._buckets) >= self._max_keys:
            self._buckets.popitem(last=False)

    def check_and_record(
        self,
        key: str,
        *,
        max_requests: int,
        window_seconds: float,
    ) -> None:
        """Check sliding-window quota for key and record a new request if allowed."""
        normalized_key = (key or "unknown").strip().lower()[:256]

        with self._lock:
            now = self._clock()
            bucket = self._prune_bucket(normalized_key, now, window_seconds)

            if bucket is not None and len(bucket) >= max_requests:
                oldest = bucket[0]
                remaining = (oldest + window_seconds) - now
                raise RateLimitExceededError(
                    retry_after_seconds=max(1, math.ceil(remaining)),
                    message="Too many requests. Please try again later.",
                )

            if bucket is not None:
                self._buckets.move_to_end(normalized_key)
                bucket.append(now)
                self._buckets[normalized_key] = (bucket, window_seconds)
                return

            self._evict_if_full(now)
            self._buckets[normalized_key] = (deque([now]), window_seconds)

    def reset(self) -> None:
        """Clear all tracked entries (intended for automated tests)."""
        with self._lock:
            self._buckets.clear()

    @property
    def tracked_key_count(self) -> int:
        """Return current number of keys stored in memory."""
        with self._lock:
            return len(self._buckets)
