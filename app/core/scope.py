"""Clube ativo de cada conta e partidas já com as edições desse time.

Os dados da EA são guardados uma vez. O que o time muda fica em tabelas
próprias e é aplicado aqui, em memória, sem nunca gravar na partida global.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.config import settings
from app.core.analytics import MatchFilters, filtered_after
from app.core.result import calc_result
from app.core.review import is_counted
from app.db.models import Club, ClubMatch, Match, MatchOverride, TrackedClub, User

Row = tuple[ClubMatch, Match]


@dataclass
class Scope:
    club_id: str
    platform: str
    name: str
    tracked: TrackedClub | None = None

    @property
    def demo(self) -> bool:
        return self.tracked is None

    @property
    def tracked_id(self) -> int | None:
        return self.tracked.id if self.tracked else None


def user_clubs(db: Session, user: User | None) -> list[TrackedClub]:
    if user is None:
        return []
    return (
        db.query(TrackedClub)
        .filter(TrackedClub.user_id == user.id, TrackedClub.is_active == 1)
        .order_by(TrackedClub.id)
        .all()
    )


def club_name(db: Session, club_id: str, platform: str, fallback: str | None = None) -> str:
    club = db.get(Club, {"club_id": club_id, "platform": platform})
    return (club.name if club and club.name else None) or fallback or f"Clube {club_id}"


def scope_of(db: Session, tracked: TrackedClub) -> Scope:
    name = club_name(db, tracked.club_id, tracked.platform, tracked.club_name)
    return Scope(tracked.club_id, tracked.platform, name, tracked)


def demo_scope(db: Session) -> Scope:
    name = club_name(db, settings.CLUB_ID, settings.PLATFORM, settings.CLUB_NAME)
    return Scope(settings.CLUB_ID, settings.PLATFORM, name)


def resolve_scope(db: Session, user: User | None) -> Scope | None:
    """Visitante: demonstração. Conta sem clube: None (vai para o cadastro de clube)."""
    if user is None:
        return demo_scope(db)
    clubs = user_clubs(db, user)
    if not clubs:
        return None
    active = next((c for c in clubs if c.id == user.active_club_id), clubs[0])
    return scope_of(db, active)


def apply_override(row: Row, override: MatchOverride) -> None:
    club_match, match = row
    status = override.status or match.review_status
    home = match.club_a_id == club_match.club_id
    if override.goals_for is not None and override.goals_against is not None:
        if match.ea_club_a_goals is None:
            set_committed_value(match, "ea_club_a_goals", match.club_a_goals)
            set_committed_value(match, "ea_club_b_goals", match.club_b_goals)
        goals_a, goals_b = override.goals_for, override.goals_against
        if not home:
            goals_a, goals_b = goals_b, goals_a
        set_committed_value(match, "club_a_goals", goals_a)
        set_committed_value(match, "club_b_goals", goals_b)
        set_committed_value(match, "result_source", "manual")
        is_win, is_draw, is_loss = calc_result(override.goals_for, override.goals_against)
        for field, value in (
            ("goals_for", override.goals_for),
            ("goals_against", override.goals_against),
            ("is_win", is_win),
            ("is_draw", is_draw),
            ("is_loss", is_loss),
        ):
            set_committed_value(club_match, field, value)
    set_committed_value(match, "review_status", status)
    set_committed_value(match, "review_note", override.note or match.review_note)
    set_committed_value(club_match, "is_ignored", 0 if is_counted(status) else 1)


def all_rows(db: Session, scope: Scope) -> list[Row]:
    """Todas as partidas do clube (inclusive anuladas), com as edições do time."""
    rows = [
        (cm, m)
        for cm, m in db.query(ClubMatch, Match)
        .join(Match, Match.match_id == ClubMatch.match_id)
        .filter(ClubMatch.club_id == scope.club_id, ClubMatch.platform == scope.platform)
        .order_by(Match.played_at.desc())
        .all()
    ]
    if scope.tracked_id is not None:
        overrides = {
            o.match_id: o
            for o in db.query(MatchOverride).filter(MatchOverride.tracked_id == scope.tracked_id)
        }
        for row in rows:
            if row[1].match_id in overrides:
                apply_override(row, overrides[row[1].match_id])
    return rows


def counted_rows(db: Session, scope: Scope, filters: MatchFilters | None = None) -> list[Row]:
    rows = [
        (cm, m) for cm, m in all_rows(db, scope) if not cm.is_ignored and is_counted(m.review_status)
    ]
    return filtered_after(rows, scope.club_id, filters or MatchFilters())


def club_names(db: Session, rows: list[Row]) -> dict[str, str]:
    ids = {m.club_a_id for _, m in rows} | {m.club_b_id for _, m in rows}
    if not ids:
        return {}
    return {
        cid: name or cid
        for cid, name in db.query(Club.club_id, Club.name).filter(Club.club_id.in_(ids))
    }
