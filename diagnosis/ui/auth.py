"""Signed HttpOnly session-cookie authentication and brute-force rate limiting for the LA Tech Web UI."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import threading
import time
from dataclasses import dataclass

from diagnosis.core.config import get_settings

SESSION_COOKIE_NAME = "la_tech_session"
SESSION_TTL_SECONDS = 12 * 3600
RATE_LIMIT_MAX_FAILURES = 10
RATE_LIMIT_WINDOW_SECONDS = 300


@dataclass(frozen=True)
class AuthConfig:
    """Resolved authentication settings (never hardcoded; loaded from env/.env)."""

    ui_user: str
    ui_password: str
    bearer_token: str
    session_secret: bytes
    disable_auth: bool = False

    @property
    def login_enabled(self) -> bool:
        return not self.disable_auth

    @property
    def password_configured(self) -> bool:
        return bool(self.ui_password)

    @property
    def any_auth_enabled(self) -> bool:
        return not self.disable_auth


def load_auth_config() -> AuthConfig:
    """Load UI login & bearer-token credentials from environment / .env (fail-closed by default)."""
    get_settings()
    ui_user = os.environ.get("LA_TECH_UI_USER", "latech").strip() or "latech"
    ui_password = os.environ.get("LA_TECH_UI_PASSWORD", "").strip()
    bearer_token = os.environ.get("LA_TECH_AUTH_TOKEN", "").strip()
    disable_auth = os.environ.get("LA_TECH_DISABLE_AUTH", "").strip().lower() in {"1", "true", "yes"}
    explicit_secret = os.environ.get("LA_TECH_SESSION_SECRET", "").strip()
    if explicit_secret:
        secret = explicit_secret.encode("utf-8")
    else:
        seed = f"la-tech-session-v1:{ui_user}:{ui_password}:{bearer_token}"
        secret = hashlib.sha256(seed.encode("utf-8")).digest()
    return AuthConfig(
        ui_user=ui_user,
        ui_password=ui_password,
        bearer_token=bearer_token,
        session_secret=secret,
        disable_auth=disable_auth,
    )


def verify_credentials(username: str, password: str, cfg: AuthConfig) -> bool:
    """Constant-time credential check against configured UI username & password."""
    if not cfg.ui_password:
        return False
    user_ok = hmac.compare_digest(username.strip().encode("utf-8"), cfg.ui_user.encode("utf-8"))
    pass_ok = hmac.compare_digest(password.encode("utf-8"), cfg.ui_password.encode("utf-8"))
    return bool(user_ok and pass_ok)


def issue_session_token(username: str, secret: bytes, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    """Create a signed, expiring session token (`<b64payload>.<hmac_hex>`)."""
    exp = int(time.time()) + ttl_seconds
    raw_payload = f"{username}:{exp}".encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw_payload).decode("ascii")
    sig = hmac.new(secret, encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def verify_session_token(token: str, cfg: AuthConfig) -> bool:
    """Verify signature, expiration, and username of a session cookie value."""
    if not token or "." not in token or not cfg.ui_password:
        return False
    encoded, _, provided_sig = token.partition(".")
    expected_sig = hmac.new(cfg.session_secret, encoded.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return False
    try:
        decoded = base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8")
        username, _, exp_str = decoded.rpartition(":")
        exp = int(exp_str)
    except (ValueError, UnicodeDecodeError):
        return False
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(username, cfg.ui_user)


class LoginRateLimiter:
    """Thread-safe per-IP sliding-window brute-force limiter."""

    def __init__(
        self,
        max_failures: int = RATE_LIMIT_MAX_FAILURES,
        window_seconds: int = RATE_LIMIT_WINDOW_SECONDS,
    ) -> None:
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _prune(self, ip: str, now: float) -> list[float]:
        cutoff = now - self._window_seconds
        recent = [ts for ts in self._failures.get(ip, []) if ts >= cutoff]
        if recent:
            self._failures[ip] = recent
        else:
            self._failures.pop(ip, None)
        return recent

    def is_blocked(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return len(self._prune(ip, now)) >= self._max_failures

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            recent = self._prune(ip, now)
            recent.append(now)
            self._failures[ip] = recent

    def clear(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)
