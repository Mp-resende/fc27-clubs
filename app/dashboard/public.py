"""Páginas abertas: início, busca, prévia do clube, link público e overlay."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_optional_user
from app.core import analytics
from app.core.ea_public_cache import EAUnavailable, clean_platform, club_preview, search_clubs
from app.core.images import share_card
from app.core.scope import club_names, counted_rows, scope_of
from app.core.track import track
from app.core.web import limit, public_url
from app.dashboard.common import STATIC, pt_letter, redirect, render
from app.db.models import TrackedClub, User

router = APIRouter()


@router.get("/")
def home(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return redirect("/dashboard")
    return render(request, "home.html", {"current_user": None, "request": request})


@router.get("/landing")
def landing(request: Request, user: User | None = Depends(get_optional_user)):
    return render(request, "home.html", {"current_user": user})


@router.get("/autoplay")
def autoplay(request: Request, user: User | None = Depends(get_optional_user)):
    return render(request, "autoplay.html", {"current_user": user})


@router.get("/explorar")
def explore(q: str = "", club_id: str = "", platform: str = "common-gen5"):
    if club_id.isdigit():
        return redirect(f"/clube/{clean_platform(platform)}/{club_id}")
    return redirect(f"/scouts?q={q[:60]}" if q else "/scouts")


@router.get("/scouts")
def scouts(request: Request, q: str = "", platform: str = "common-gen5",
           db: Session = Depends(get_db), user: User | None = Depends(get_optional_user)):
    q, platform = q.strip()[:60], clean_platform(platform)
    results, problem = None, None
    if q:
        limit(request, "search")
        track(db, "search", user.id if user else None)
        if q.isdigit():
            return redirect(f"/clube/{platform}/{q}")
        try:
            results = search_clubs(q, platform)
        except EAUnavailable:
            problem = "ea"
        else:
            if not results:
                problem = "nada"
    return render(request, "public/scouts.html",
                  {"user": user, "q": q, "platform": platform, "results": results, "problem": problem})


@router.get("/clube/{platform}/{club_id}")
def preview(platform: str, club_id: str, request: Request,
            user: User | None = Depends(get_optional_user)):
    limit(request, "search")
    platform, problem, data = clean_platform(platform), None, {}
    try:
        data = club_preview(club_id, platform)
    except EAUnavailable:
        problem = "ea"
    if not data.get("name") and not problem:
        problem = "nada"
    return render(request, "public/preview.html",
                  {"user": user, "club": data, "problem": problem, "club_id": club_id,
                   "platform": platform}, 200)


def _shared(db: Session, field, token: str):
    tracked = db.query(TrackedClub).filter(field == token, TrackedClub.is_active == 1).first() if token else None
    if tracked is None:
        raise HTTPException(404, "Este link foi desativado ou não existe.")
    scope = scope_of(db, tracked)
    return scope, counted_rows(db, scope)


@router.get("/p/{token}")
def shared_page(token: str, request: Request, db: Session = Depends(get_db)):
    scope, rows = _shared(db, TrackedClub.share_token, token)
    names = club_names(db, rows)
    recent = [(cm, m, names.get(analytics.opponent_id(m, scope.club_id), "Adversário"),
               pt_letter(analytics.result_letter(cm))) for cm, m in rows[:10]]
    track(db, "share_view", ref=str(scope.tracked_id))
    return render(request, "public/shared.html", {
        "club": scope, "local": analytics.local_summary(rows), "recent": recent,
        "top": analytics.player_aggregates(db, scope.club_id, rows)[:5],
        "url": f"{public_url(request)}/p/{token}", "token": token})


@router.get("/p/{token}/og.png")
def shared_image(token: str, request: Request, db: Session = Depends(get_db)) -> Response:
    scope, rows = _shared(db, TrackedClub.share_token, token)
    site = public_url(request).split("://", 1)[-1]
    return Response(share_card(scope.name, analytics.local_summary(rows), site), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=600"})


@router.get("/obs/{token}")
def overlay(token: str, request: Request, db: Session = Depends(get_db)):
    scope, rows = _shared(db, TrackedClub.overlay_token, token)
    since = (datetime.now(timezone.utc) - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
    session = [(cm, m) for cm, m in rows if m.played_at >= since]
    return render(request, "public/overlay.html", {"club": scope, "local": analytics.local_summary(session)})


@router.get("/privacidade")
def privacy(request: Request, user: User | None = Depends(get_optional_user)):
    return render(request, "public/privacy.html", {"user": user})


@router.get("/termos")
def terms(request: Request, user: User | None = Depends(get_optional_user)):
    return render(request, "public/terms.html", {"user": user})


@router.get("/sw.js")
def service_worker() -> FileResponse:
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC / "assets" / "icone-32.png", media_type="image/png")


@router.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")
