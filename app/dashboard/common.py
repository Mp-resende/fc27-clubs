"""Ambiente de templates e contexto comum a todas as telas."""

from __future__ import annotations

import pathlib
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_optional_user
from app.config import settings
from app.core.ea_public_cache import PLATFORMS
from app.core.scope import Scope, resolve_scope, user_clubs
from app.core.web import csrf_token
from app.db.models import User

STATIC = pathlib.Path(__file__).parent / "static"
templates = Jinja2Templates(directory=str(pathlib.Path(__file__).parent / "templates"))
BRT = timezone(timedelta(hours=-3))


def when(value: object, fmt: str = "%d/%m %H:%M") -> str:
    """Data ISO ou timestamp para o horário de Brasília."""
    try:
        if isinstance(value, (int, float)):
            moment = datetime.fromtimestamp(value, timezone.utc)
        else:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OSError):
        return "—"
    return moment.astimezone(BRT).strftime(fmt)


def pt_letter(letter: str) -> str:
    """V(itória), E(mpate), D(errota)."""
    return {"W": "V", "D": "E", "L": "D"}.get(letter, letter)


templates.env.filters["when"] = when
templates.env.filters["pt"] = pt_letter
templates.env.globals.update(csrf_token=csrf_token, PLATFORMS=PLATFORMS, settings=settings)


def render(request: Request, name: str, context: dict[str, Any] | None = None, status: int = 200):
    token = csrf_token(request)
    response = templates.TemplateResponse(request, name, context or {}, status_code=status)
    if request.cookies.get("csrf") != token:
        set_cookie(request, response, "csrf", token)
    return response


def set_cookie(request: Request, response: Any, name: str, value: str, days: int = 30) -> None:
    from app.core.security import is_secure_cookie

    response.set_cookie(name, value, httponly=True, samesite="lax", max_age=days * 86400,
                        secure=is_secure_cookie(request, settings.COOKIE_SECURE))


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def go(url: str) -> HTTPException:
    return HTTPException(303, headers={"Location": url})


class Ctx:
    def __init__(self, db: Session, user: User | None, scope: Scope) -> None:
        self.db, self.user, self.scope = db, user, scope

    def page(self, request: Request, name: str, **extra: Any):
        return render(request, name, {
            "user": self.user, "scope": self.scope,
            "clubs": user_clubs(self.db, self.user), **extra,
        })


def viewer(db: Session = Depends(get_db), user: User | None = Depends(get_optional_user)) -> Ctx:
    """Leitura: conta com time ou visitante na demonstração."""
    scope = resolve_scope(db, user)
    if scope is None:
        raise go("/meus-clubes")
    return Ctx(db, user, scope)


def owner(ctx: Ctx = Depends(viewer)) -> Ctx:
    """Escrita e leitura privada: só o dono, nunca a demonstração."""
    if ctx.user is None or ctx.scope.demo:
        raise go("/login?erro=Entre+na+sua+conta+para+continuar.")
    return ctx
