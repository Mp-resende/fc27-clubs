from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import secrets
import threading
import time

from sqlalchemy.orm import Session

from app.db.models import User, UserSession

PBKDF2_ITERATIONS = 600_000
LEGACY_PBKDF2_ITERATIONS = 100_000


class LoginRateLimiter:
    """Simple in-memory sliding-window rate limiter keyed by client IP."""

    def __init__(self, max_attempts: int = 10, window_seconds: int = 60) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._attempts[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_attempts:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()


login_rate_limiter = LoginRateLimiter(max_attempts=10, window_seconds=60)


def is_secure_cookie(request: object, configured: bool | None = None) -> bool:
    """Return True when session cookies should carry the Secure flag."""
    if configured is not None:
        return configured
    url = getattr(request, "url", None)
    headers = getattr(request, "headers", {}) or {}
    scheme = getattr(url, "scheme", "") if url is not None else ""
    proto = headers.get("x-forwarded-proto", "")
    return str(scheme).lower() == "https" or str(proto).lower() == "https"


def now_iso() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(password: str) -> tuple[str, str]:
    """Generate a cryptographic salt and hash a password using PBKDF2-HMAC-SHA256."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return salt, f"pbkdf2_sha256${PBKDF2_ITERATIONS}${digest}"


def verify_password(password: str, salt: str, password_hash: str) -> bool:
    """Safely verify a password against stored salt and hash in constant time."""
    if password_hash.startswith("pbkdf2_sha256$"):
        try:
            _, iter_str, stored_hex = password_hash.split("$", 2)
            iterations = int(iter_str)
        except ValueError:
            return False
    else:
        iterations = LEGACY_PBKDF2_ITERATIONS
        stored_hex = password_hash

    candidate_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return hmac.compare_digest(candidate_hash, stored_hex)


def create_user_session(db: Session, user_id: int, days_valid: int = 30) -> str:
    """Create and persist a new session token for the user."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires_dt = now + timedelta(days=days_valid)

    session = UserSession(
        token=token,
        user_id=user_id,
        created_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        expires_at=expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    db.add(session)
    db.commit()
    return token


def get_user_by_session(db: Session, token: str | None) -> User | None:
    """Return User associated with token if token is valid and not expired."""
    if not token:
        return None

    sess = db.get(UserSession, token)
    if not sess:
        return None

    now_str = now_iso()
    if sess.expires_at < now_str:
        db.delete(sess)
        db.commit()
        return None

    return sess.user


def delete_session(db: Session, token: str) -> None:
    """Revoke and delete a session token."""
    sess = db.get(UserSession, token)
    if sess:
        db.delete(sess)
        db.commit()
