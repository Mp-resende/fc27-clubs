from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.worker.collect import collection_health

router = APIRouter(tags=["health"])


@router.get("/health")
def health(db: Session = Depends(get_db)) -> JSONResponse:
    """503 só quando o banco cai; coleta atrasada aparece como ``degraded``."""
    try:
        db.execute(text("SELECT 1"))
        collection = collection_health(db)
    except Exception:  # noqa: BLE001
        return JSONResponse({"status": "down", "site": "ok", "db": "erro"}, status_code=503)
    status = "ok" if collection["status"] == "ok" else "degraded"
    return JSONResponse({"status": status, "site": "ok", "db": "ok", "coleta": collection})
