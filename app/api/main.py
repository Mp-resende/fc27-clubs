from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routers import health, public_ea, tasks, team
from app.config import settings
from app.dashboard import account, public
from app.dashboard import team as team_pages
from app.dashboard.common import STATIC, render
from app.db import migrate

log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    log.info("api.startup")
    migrate.upgrade()
    yield


app = FastAPI(title="Upzin Scouts", version="1.0.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    # links privados (/p, /obs, /redefinir) não vazam no Referer
    secret = request.url.path.startswith(("/p/", "/obs/", "/redefinir/"))
    headers.setdefault("Referrer-Policy", "no-referrer" if secret else "strict-origin-when-cross-origin")
    if request.cookies.get("fc27_session") and not request.url.path.startswith("/static/"):
        headers.setdefault("Cache-Control", "private, no-store")
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 303:
        return JSONResponse(None, status_code=303, headers=exc.headers)
    if request.url.path.startswith(("/api/", "/tarefas/")):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return render(request, "public/error.html",
                  {"code": exc.status_code, "detail": exc.detail}, exc.status_code)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.error("api.unhandled_exception", path=request.url.path, error=type(exc).__name__)
    return JSONResponse({"detail": "Erro interno. Já registramos."}, status_code=500)


for module in (health, public_ea, team, tasks):
    app.include_router(module.router)
app.include_router(public.router)
app.include_router(account.router)
app.include_router(team_pages.router)

if settings.BILLING_ENABLED:
    # código de pagamento preservado; desligado, nenhuma rota dele existe
    from app.api.routers import payments
    from app.dashboard import billing

    app.include_router(payments.router)
    app.include_router(billing.router)

app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
