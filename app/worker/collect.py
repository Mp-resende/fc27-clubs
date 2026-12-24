"""Coleta por clube: falhas isoladas, espera progressiva e sem concorrência."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.ea_public_cache import make_client
from app.db.models import ClubSync, TrackedClub
from app.worker.ingestor import DEFAULT_MATCH_TYPES, ingest

log = structlog.get_logger(__name__)

FRESH_MINUTES = 20  # o agendador passa a cada ~10 min: cada clube fica abaixo de 30
MANUAL_MINUTES = 3
LOCK_MINUTES = 5


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def active_clubs(db: Session) -> list[tuple[str, str]]:
    pairs = {
        (c, p)
        for c, p in db.query(TrackedClub.club_id, TrackedClub.platform)
        .filter(TrackedClub.is_active == 1)
        .distinct()
    }
    pairs.add((settings.CLUB_ID, settings.PLATFORM))  # a demonstração também fica viva
    return sorted(pairs)


def sync_state(db: Session, club_id: str, platform: str) -> ClubSync:
    key = {"club_id": club_id, "platform": platform}
    state = db.get(ClubSync, key)
    if state is None:
        state = ClubSync(club_id=club_id, platform=platform, failures=0)
        db.add(state)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            state = db.get(ClubSync, key)
    return state


def collect_club(db: Session, club_id: str, platform: str, *, manual: bool = False,
                 client: object | None = None) -> str:
    """Retorna ``ok``, ``error``, ``wait`` (recente/em espera) ou ``busy``."""
    now = datetime.now(timezone.utc)
    state = sync_state(db, club_id, platform)
    if manual:
        recent = _iso(now - timedelta(minutes=MANUAL_MINUTES))
        if state.last_attempt_at and state.last_attempt_at > recent:
            return "wait"
    elif state.next_attempt_at and state.next_attempt_at > _iso(now):
        return "wait"

    locked = db.execute(
        update(ClubSync)
        .where(ClubSync.club_id == club_id, ClubSync.platform == platform,
               or_(ClubSync.lock_until.is_(None), ClubSync.lock_until < _iso(now)))
        .values(lock_until=_iso(now + timedelta(minutes=LOCK_MINUTES)), last_attempt_at=_iso(now))
    ).rowcount
    db.commit()
    if not locked:
        return "busy"

    error: str | None = None
    try:
        result = ingest(club_id=club_id, session=db, client=client or make_client(platform),
                        parser_version=settings.PARSER_VERSION, platform=platform)
        if result.errors and result.matches_returned == 0 and len(result.errors) >= len(DEFAULT_MATCH_TYPES):
            error = "; ".join(result.errors)
    except Exception as exc:  # noqa: BLE001 - um clube nunca derruba os outros
        db.rollback()
        error = str(exc)

    state = sync_state(db, club_id, platform)
    done = datetime.now(timezone.utc)
    state.lock_until = None
    if error:
        state.failures = (state.failures or 0) + 1
        wait = min(5 * 2 ** (state.failures - 1), 240)
        state.last_error = error[:500]
    else:
        state.failures, state.last_error, state.last_success_at = 0, None, _iso(done)
        wait = FRESH_MINUTES
    state.next_attempt_at = _iso(done + timedelta(minutes=wait))
    db.commit()
    return "error" if error else "ok"


def collect_due(db: Session, budget_seconds: float = 240) -> dict[str, int]:
    import time

    start, totals = time.monotonic(), {"ok": 0, "error": 0, "wait": 0, "busy": 0, "adiado": 0}
    clubs = active_clubs(db)
    # quem está há mais tempo sem sucesso vai primeiro
    clubs.sort(key=lambda key: sync_state(db, *key).last_success_at or "")
    for club_id, platform in clubs:
        if time.monotonic() - start > budget_seconds:
            totals["adiado"] += 1
            continue
        totals[collect_club(db, club_id, platform)] += 1
    return totals


def collection_health(db: Session) -> dict[str, object]:
    clubs = active_clubs(db)
    states = [db.get(ClubSync, {"club_id": c, "platform": p}) for c, p in clubs]
    last = max((s.last_success_at for s in states if s and s.last_success_at), default=None)
    limit = _iso(datetime.now(timezone.utc) - timedelta(minutes=45))
    late = sum(1 for s in states if not s or not s.last_success_at or s.last_success_at < limit)
    status = "ok" if late == 0 else ("parcial" if late < len(clubs) else "atrasada")
    return {"status": status, "clubs": len(clubs), "late": late, "last_success": last}
