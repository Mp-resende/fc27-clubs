"""Tarefas chamadas pelo agendador (GitHub Actions)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.dump import dump_database, encrypt
from app.core.oidc import require_actions
from app.worker.collect import collect_due, collection_health

router = APIRouter(prefix="/tarefas", tags=["tarefas"], dependencies=[Depends(require_actions)])


@router.get("/backup")
def backup(db: Session = Depends(get_db)) -> Response:
    blob = encrypt(dump_database(db.get_bind()))  # type: ignore[arg-type]
    return Response(blob, media_type="application/octet-stream")


@router.post("/coletar")
def collect(db: Session = Depends(get_db)) -> dict[str, object]:
    totals = collect_due(db, budget_seconds=80)
    return {"resultado": totals, "coleta": collection_health(db)}
