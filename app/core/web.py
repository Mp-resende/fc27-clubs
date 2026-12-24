"""IP real, limite de tentativas, CSRF e e-mail."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets

import httpx
import structlog
from fastapi import HTTPException, Request

from app.config import settings
from app.core.security import LoginRateLimiter

log = structlog.get_logger(__name__)

_LIMITS = {
    "login": LoginRateLimiter(10, 60),
    "signup": LoginRateLimiter(5, 3600),
    "search": LoginRateLimiter(30, 60),
    "sync": LoginRateLimiter(6, 300),
    "reset": LoginRateLimiter(5, 3600),
}


def client_ip(request: Request) -> str:
    # No Render o tráfego passa pela Cloudflare, que sobrescreve este cabeçalho.
    if os.environ.get("RENDER"):
        forwarded = request.headers.get("cf-connecting-ip") or request.headers.get("true-client-ip")
        if forwarded:
            return forwarded.strip()
    return request.client.host if request.client else "unknown"


def limit(request: Request, kind: str, extra: str = "") -> None:
    if not _LIMITS[kind].allow(f"{client_ip(request)}|{extra}"):
        raise HTTPException(429, "Muitas tentativas. Aguarde um pouco e tente de novo.")


def reset_limits() -> None:
    for limiter in _LIMITS.values():
        limiter.reset()


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def csrf_token(request: Request) -> str:
    token = getattr(request.state, "csrf", None) or request.cookies.get("csrf")
    if not token:
        token = secrets.token_urlsafe(24)
    request.state.csrf = token
    return token


async def csrf_protect(request: Request) -> None:
    """Exige, em todo POST de formulário, o mesmo valor do cookie."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    cookie = request.cookies.get("csrf", "")
    form = await request.form()
    sent = str(form.get("csrf_token", ""))
    if not cookie or not hmac.compare_digest(cookie.encode(), sent.encode()):
        raise HTTPException(403, "Sua sessão expirou. Volte, atualize a página e tente de novo.")


def public_url(request: Request) -> str:
    if settings.PUBLIC_URL:
        return settings.PUBLIC_URL.rstrip("/")
    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{scheme}://{request.headers.get('host', request.url.netloc)}"


def email_enabled() -> bool:
    return bool(settings.RESEND_API_KEY and settings.EMAIL_FROM)


def send_email(to: str, subject: str, text: str) -> bool:
    if not email_enabled():
        return False
    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
            json={"from": settings.EMAIL_FROM, "to": [to], "subject": subject, "text": text},
            timeout=15,
        )
        response.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.error("email.failed", error=str(exc))
        return False
