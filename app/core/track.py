"""Contagem própria de uso (sem rastreadores)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.models import UsageEvent


def track(db: Session, name: str, user_id: int | None = None, ref: str = "") -> None:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    key = {"name": name, "user_id": user_id or 0, "day": day, "ref": ref[:64]}
    try:
        row = db.query(UsageEvent).filter_by(**key).first()
        if row:
            row.count += 1
        else:
            db.add(UsageEvent(**key, count=1))
        db.commit()
    except Exception:  # noqa: BLE001 - medição nunca quebra a página
        db.rollback()


def report(db: Session) -> dict[str, int]:
    totals: dict[str, int] = {}
    visits: dict[int, list[str]] = {}
    signups: dict[int, str] = {}
    for row in db.query(UsageEvent):
        totals[row.name] = totals.get(row.name, 0) + row.count
        if row.name == "visit":
            visits.setdefault(row.user_id, []).append(row.day)
        elif row.name == "signup":
            signups[row.user_id] = row.day
    returned = 0
    for user_id, first in signups.items():
        start = datetime.fromisoformat(first)
        returned += any(1 <= (datetime.fromisoformat(d) - start).days <= 7 for d in visits.get(user_id, []))
    totals["returned_7d"] = returned
    return totals
