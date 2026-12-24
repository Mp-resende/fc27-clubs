"""API do time (bot do Telegram e integrações). Autentica por chave da conta."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core import insights
from app.core.player_analytics import (
    compare_players_profiles,
    get_player_full_profile,
    get_team_of_the_week,
    search_suggest_entities,
)
from app.core.scope import Scope, counted_rows, resolve_scope, scope_of, user_clubs
from app.core.security import get_user_by_session
from app.core.web import sha256
from app.db.models import User

router = APIRouter(prefix="/api/v1", tags=["time"])


def api_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Só ``Authorization: Bearer`` (sem cookie, logo sem risco de CSRF)."""
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else ""
    user = None
    if token.startswith("upz_"):
        user = db.query(User).filter(User.api_key_hash == sha256(token)).first()
    elif token:
        user = get_user_by_session(db, token)
    if user is None:
        raise HTTPException(401, "Informe a chave da sua conta (Minha conta > Chave do bot).")
    return user


class Team:
    def __init__(self, db: Session, scope: Scope) -> None:
        self.db, self.scope = db, scope
        self.rows = counted_rows(db, scope)
        self.match_ids = [m.match_id for _, m in self.rows]

    def players(self) -> set[str]:
        return {s.player_key for s in insights.team_stats(self.db, self.scope.club_id, self.rows)}


def team(user: User = Depends(api_user), db: Session = Depends(get_db)) -> Team:
    scope = resolve_scope(db, user)
    if scope is None:
        raise HTTPException(404, "Sua conta ainda não tem time.")
    return Team(db, scope)


@router.get("/search/suggest")
def suggest(q: str = Query(..., min_length=2, max_length=60), type: str = "players",
            limit: int = Query(15, ge=1, le=50), t: Team = Depends(team)) -> list[dict[str, Any]]:
    mine = t.players()
    found = search_suggest_entities(t.db, q, "players", 50)
    return [p for p in found if p["id"] in mine][:limit]


def _profile(t: Team, key: str) -> dict[str, Any]:
    if key not in t.players():
        raise HTTPException(404, "Jogador não encontrado no seu time.")
    return get_player_full_profile(t.db, key, club_id=t.scope.club_id, match_ids=t.match_ids)


@router.get("/players/compare")
def compare(vs: str, t: Team = Depends(team)) -> dict[str, Any]:
    keys = [k.strip() for k in vs.split(",") if k.strip()][:4]
    mine = t.players()
    if len(keys) < 2 or any(k not in mine for k in keys):
        raise HTTPException(400, "Escolha dois jogadores do seu time.")
    return compare_players_profiles(t.db, keys, club_id=t.scope.club_id, match_ids=t.match_ids)


@router.get("/players/{player_key}/profile")
def profile(player_key: str, t: Team = Depends(team)) -> dict[str, Any]:
    return _profile(t, player_key)


@router.get("/analytics/totw")
def totw(days: int = Query(7, ge=1, le=90), t: Team = Depends(team)) -> dict[str, Any]:
    return get_team_of_the_week(t.db, days, club_id=t.scope.club_id, match_ids=t.match_ids)


@router.get("/clubs/{club_id}/lineups")
def lineups(club_id: str, user: User = Depends(api_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    if club_id == "active":
        scope = resolve_scope(db, user)
    else:
        tracked = next((c for c in user_clubs(db, user) if c.club_id == club_id), None)
        scope = scope_of(db, tracked) if tracked else None
    if scope is None:
        raise HTTPException(404, "Este clube não está na sua conta.")
    club_id = scope.club_id
    data = insights.chemistry(db, club_id, counted_rows(db, scope))
    return {
        "club_id": club_id,
        "club_name": scope.name,
        "lineups": [
            {"matches_together": g["matches"], "wins": g["wins"], "win_rate_pct": g["rate"],
             "players": [{"player_key": k, "name": n} for k, n in zip(g["keys"], g["names"])]}
            for g in data["lineups"]
        ],
    }
