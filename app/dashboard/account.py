"""Cadastro, login, senha, clubes da conta e administração."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_optional_user
from app.config import settings
from app.core import track as usage
from app.core.ea_public_cache import EAUnavailable, clean_platform, club_preview, search_clubs
from app.core.scope import user_clubs
from app.core.security import create_user_session, delete_session, hash_password, now_iso, verify_password
from app.core.web import (
    csrf_protect,
    email_enabled,
    limit,
    public_url,
    send_email,
    sha256,
)
from app.dashboard.common import go, redirect, render, set_cookie
from app.db.models import (
    Championship,
    Classification,
    ClubSync,
    IngestRun,
    MatchEvidence,
    MatchOverride,
    PasswordReset,
    PaymentOrder,
    PlayerLink,
    TrackedClub,
    UsageEvent,
    User,
    UserSession,
)
from app.worker.collect import active_clubs, collect_club

router = APIRouter(dependencies=[Depends(csrf_protect)])
MIN_PASSWORD = 8
MAX_CLUBS = 5


def member(user: User | None = Depends(get_optional_user)) -> User:
    if user is None:
        raise go("/login?erro=" + quote("Entre na sua conta para continuar."))
    return user


def admin(user: User = Depends(member)) -> User:
    emails = {e.strip().lower() for e in settings.ADMIN_EMAILS.split(",") if e.strip()}
    if user.email not in emails:
        raise HTTPException(404)
    return user


def _initial_collect(club_id: str, platform: str) -> None:
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        collect_club(db, club_id, platform, manual=True)


def add_club(db: Session, user: User, club_id: str, platform: str, tasks: BackgroundTasks) -> TrackedClub:
    platform = clean_platform(platform)
    if not club_id.isdigit() or len(club_id) > 12:
        raise ValueError("Clube inválido.")
    existing = db.query(TrackedClub).filter_by(user_id=user.id, club_id=club_id, platform=platform).first()
    if (existing is None or not existing.is_active) and len(user_clubs(db, user)) >= MAX_CLUBS:
        raise ValueError(f"Cada conta acompanha até {MAX_CLUBS} clubes.")
    if existing is None:
        try:
            name = club_preview(club_id, platform).get("name")
        except EAUnavailable:
            name = None
        existing = TrackedClub(user_id=user.id, club_id=club_id, platform=platform,
                               club_name=name, is_active=1, created_at=now_iso())
        db.add(existing)
    existing.is_active = 1
    db.commit()
    user.active_club_id = existing.id
    db.commit()
    usage.track(db, "club_connected", user.id, club_id)
    # coleta já na resposta: o capitão cai no painel com partidas
    collect_club(db, club_id, platform, manual=True)
    return existing


def _login_response(request: Request, db: Session, user: User, url: str):
    response = redirect(url)
    set_cookie(request, response, "fc27_session", create_user_session(db, user.id))
    return response


@router.get("/cadastro")
def signup_page(request: Request, clube: str = "", plataforma: str = "common-gen5",
                user: User | None = Depends(get_optional_user)):
    if user:
        return redirect("/meus-clubes")
    return render(request, "account/signup.html",
                  {"club_id": clube if clube.isdigit() else "", "platform": clean_platform(plataforma)})


@router.post("/cadastro")
def signup(request: Request, tasks: BackgroundTasks, email: str = Form(...), password: str = Form(...),
           club_id: str = Form(""), platform: str = Form("common-gen5"), aceite: str = Form(""),
           db: Session = Depends(get_db)):
    email = email.strip().lower()

    def fail(message: str, status: int = 400):
        return render(request, "account/signup.html",
                      {"club_id": club_id, "platform": platform, "email": email, "erro": message}, status)

    limit(request, "signup")
    if len(email) > 254 or "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        return fail("Informe um e-mail válido.")
    if not MIN_PASSWORD <= len(password) <= 200:
        return fail(f"A senha precisa ter pelo menos {MIN_PASSWORD} caracteres.")
    if not aceite:
        return fail("Para criar a conta, aceite os termos e a política de privacidade.")
    if db.query(User).filter(User.email == email).first():
        return fail("Este e-mail já tem conta. Use Entrar ou recupere a senha.")
    salt, digest = hash_password(password)
    user = User(email=email, password_hash=digest, salt=salt, plan_tier="free",
                created_at=now_iso(), updated_at=now_iso(), terms_accepted_at=now_iso())
    db.add(user)
    db.commit()
    usage.track(db, "signup", user.id)
    url = "/meus-clubes?msg=" + quote("Conta criada. Agora escolha o seu time.")
    if club_id.isdigit():
        try:
            add_club(db, user, club_id, platform, tasks)
            url = "/dashboard?msg=" + quote("Conta criada e time conectado.")
        except ValueError as exc:
            url = "/meus-clubes?erro=" + quote(str(exc))
    return _login_response(request, db, user, url)


@router.get("/login")
def login_page(request: Request, user: User | None = Depends(get_optional_user)):
    return redirect("/dashboard") if user else render(request, "account/login.html")


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    email = email.strip().lower()[:254]
    limit(request, "login")
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(password[:200], user.salt, user.password_hash):
        return render(request, "account/login.html", {"email": email, "erro": "E-mail ou senha incorretos."}, 401)
    return _login_response(request, db, user, "/dashboard")


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get("fc27_session")
    if token:
        delete_session(db, token)
    response = redirect("/login?msg=" + quote("Você saiu da sua conta."))
    response.delete_cookie("fc27_session")
    return response


@router.get("/recuperar-senha")
def forgot_page(request: Request):
    return render(request, "account/forgot.html", {"email_enabled": email_enabled()})


def _new_reset(db: Session, user: User, minutes: int = 30) -> str:
    token = secrets.token_urlsafe(32)
    db.query(PasswordReset).filter(PasswordReset.user_id == user.id).delete()
    expires = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.add(PasswordReset(token_hash=sha256(token), user_id=user.id, expires_at=expires))
    db.commit()
    return token


@router.post("/recuperar-senha")
def forgot(request: Request, tasks: BackgroundTasks, email: str = Form(...), db: Session = Depends(get_db)):
    limit(request, "reset")
    user = db.query(User).filter(User.email == email.strip().lower()).first()
    if user and email_enabled():
        link = f"{public_url(request)}/redefinir/{_new_reset(db, user)}"
        tasks.add_task(send_email, user.email, "Redefinir senha do Upzin Scouts",
                       f"Abra o link para criar uma nova senha (vale por 30 minutos):\n\n{link}\n\n"
                       "Se você não pediu, ignore este e-mail.")
    # mesma resposta para qualquer e-mail
    return render(request, "account/forgot.html", {"email_enabled": email_enabled(), "sent": True})


def _valid_reset(db: Session, token: str) -> PasswordReset:
    row = db.get(PasswordReset, sha256(token))
    if row is None or row.used_at or row.expires_at < now_iso():
        raise go("/recuperar-senha?erro=" + quote("Este link expirou ou já foi usado."))
    return row


@router.get("/redefinir/{token}")
def reset_page(token: str, request: Request, db: Session = Depends(get_db)):
    _valid_reset(db, token)
    return render(request, "account/reset.html", {"token": token})


@router.post("/redefinir/{token}")
def reset(token: str, request: Request, password: str = Form(...), db: Session = Depends(get_db)):
    limit(request, "login")
    row = _valid_reset(db, token)
    if not MIN_PASSWORD <= len(password) <= 200:
        return render(request, "account/reset.html",
                      {"token": token, "erro": f"Use pelo menos {MIN_PASSWORD} caracteres."}, 400)
    user = db.get(User, row.user_id)
    user.salt, user.password_hash = hash_password(password)
    user.updated_at, row.used_at = now_iso(), now_iso()
    db.query(UserSession).filter(UserSession.user_id == user.id).delete()
    user.api_key_hash = None
    db.commit()
    return redirect("/login?msg=" + quote("Senha alterada. Entre com a nova senha."))


@router.get("/meus-clubes")
def my_clubs(request: Request, q: str = "", platform: str = "common-gen5",
             user: User = Depends(member), db: Session = Depends(get_db)):
    q, platform = q.strip()[:60], clean_platform(platform)
    results, problem = None, None
    if q:
        limit(request, "search")
        usage.track(db, "search", user.id)
        if q.isdigit():
            return redirect(f"/clube/{platform}/{q}")
        try:
            results = search_clubs(q, platform)
            problem = None if results else "nada"
        except EAUnavailable:
            problem = "ea"
    return render(request, "account/clubs.html",
                  {"user": user, "clubs": user_clubs(db, user), "q": q, "platform": platform,
                   "results": results, "problem": problem})


@router.post("/meus-clubes/adicionar")
def add_tracked(request: Request, tasks: BackgroundTasks, club_id: str = Form(...),
                platform: str = Form("common-gen5"), user: User = Depends(member),
                db: Session = Depends(get_db)):
    limit(request, "sync", str(user.id))
    try:
        add_club(db, user, club_id.strip(), platform, tasks)
    except ValueError as exc:
        return redirect("/meus-clubes?erro=" + quote(str(exc)))
    return redirect("/dashboard?msg=" + quote("Time conectado."))


def _own_club(db: Session, user: User, tracked_id: int) -> TrackedClub:
    club = db.get(TrackedClub, tracked_id)
    if club is None or club.user_id != user.id:
        raise HTTPException(404, "Clube não encontrado.")
    return club


@router.post("/clube-ativo")
def set_active(tracked_id: int = Form(...), user: User = Depends(member), db: Session = Depends(get_db)):
    user.active_club_id = _own_club(db, user, tracked_id).id
    db.commit()
    return redirect("/dashboard")


@router.post("/meus-clubes/remover/{tracked_id}")
def remove_club(tracked_id: int, user: User = Depends(member), db: Session = Depends(get_db)):
    club = _own_club(db, user, tracked_id)
    # só desativa: revisões e campeonatos voltam se o time for adicionado de novo
    club.is_active, club.share_token, club.overlay_token = 0, None, None
    db.commit()
    return redirect("/meus-clubes?msg=" + quote("Time removido da sua conta."))


@router.get("/conta")
def account(request: Request, user: User = Depends(member), db: Session = Depends(get_db)):
    return render(request, "account/account.html", {"user": user, "clubs": user_clubs(db, user)})


@router.post("/conta/chave")
def api_key(request: Request, user: User = Depends(member), db: Session = Depends(get_db)):
    key = "upz_" + secrets.token_urlsafe(32)
    user.api_key_hash = sha256(key)
    db.commit()
    return render(request, "account/account.html",
                  {"user": user, "clubs": user_clubs(db, user), "new_key": key})


def _rows(db: Session, model, *criteria) -> list[dict]:
    return [{c.name: getattr(row, c.name) for c in model.__table__.columns if c.name != "content"}
            for row in db.query(model).filter(*criteria)]


@router.get("/conta/exportar")
def export_account(user: User = Depends(member), db: Session = Depends(get_db)) -> Response:
    ids = [c.id for c in db.query(TrackedClub).filter(TrackedClub.user_id == user.id)]
    data = {
        "conta": {"email": user.email, "criada_em": user.created_at, "aceite_em": user.terms_accepted_at},
        "clubes": [{k: v for k, v in row.items() if not k.endswith("_token")}
                   for row in _rows(db, TrackedClub, TrackedClub.user_id == user.id)],
        "revisoes": _rows(db, MatchOverride, MatchOverride.tracked_id.in_(ids)),
        "campeonatos": _rows(db, Championship, Championship.tracked_id.in_(ids)),
        "classificacoes": _rows(db, Classification, Classification.tracked_id.in_(ids)),
        "vinculos": _rows(db, PlayerLink, PlayerLink.tracked_id.in_(ids)),
        "prints": _rows(db, MatchEvidence, MatchEvidence.tracked_id.in_(ids)),
    }
    return Response(json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="upzin-minha-conta.json"'})


@router.post("/conta/excluir")
def delete_account(request: Request, password: str = Form(...), user: User = Depends(member),
                   db: Session = Depends(get_db)):
    limit(request, "login")
    if not verify_password(password, user.salt, user.password_hash):
        return redirect("/conta?erro=" + quote("Senha incorreta. Nada foi apagado."))
    ids = [c.id for c in db.query(TrackedClub).filter(TrackedClub.user_id == user.id)]
    for model in (MatchEvidence, Classification, MatchOverride, PlayerLink, Championship):
        db.query(model).filter(model.tracked_id.in_(ids)).delete(synchronize_session=False)
    for model in (TrackedClub, UserSession, PasswordReset, PaymentOrder, UsageEvent):
        db.query(model).filter(model.user_id == user.id).delete(synchronize_session=False)
    db.query(User).filter(User.id == user.id).delete(synchronize_session=False)
    db.commit()
    response = redirect("/scouts?msg=" + quote("Sua conta e seus dados foram apagados."))
    response.delete_cookie("fc27_session")
    return response


def _admin_context(db: Session, user: User) -> dict:
    clubs = []
    for club_id, platform in active_clubs(db):
        clubs.append((club_id, platform, db.get(ClubSync, {"club_id": club_id, "platform": platform})))
    return {
        "user": user, "accounts": db.query(User).order_by(User.id.desc()).limit(100).all(),
        "total": db.query(User).count(), "clubs": clubs, "metrics": usage.report(db),
        "errors": db.query(IngestRun).filter(IngestRun.status != "success")
        .order_by(IngestRun.id.desc()).limit(10).all(),
    }


@router.get("/admin")
def admin_page(request: Request, user: User = Depends(admin), db: Session = Depends(get_db)):
    return render(request, "account/admin.html", _admin_context(db, user))


@router.post("/admin/redefinicao")
def admin_reset(request: Request, email: str = Form(...), user: User = Depends(admin),
                db: Session = Depends(get_db)):
    target = db.query(User).filter(User.email == email.strip().lower()).first()
    link = f"{public_url(request)}/redefinir/{_new_reset(db, target, 120)}" if target else None
    return render(request, "account/admin.html",
                  {**_admin_context(db, user), "reset_link": link, "reset_missing": target is None})
