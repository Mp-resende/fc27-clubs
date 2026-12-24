from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.core.ea_public_cache import EAUnavailable, club_preview, search_clubs
from app.core.web import limit

router = APIRouter(prefix="/api/v1/public", tags=["public"])


@router.get("/ea/search")
def search(request: Request, q: str = Query(..., min_length=2, max_length=60),
           platform: str = "common-gen5") -> dict[str, object]:
    limit(request, "search")
    try:
        clubs = search_clubs(q, platform)
    except EAUnavailable as exc:
        raise HTTPException(502, "A EA não respondeu. Tente de novo em instantes.") from exc
    return {"ok": True, "count": len(clubs), "clubs": clubs}


@router.get("/ea/clubs/{club_id}")
def club(request: Request, club_id: str, platform: str = "common-gen5") -> dict[str, object]:
    limit(request, "search")
    try:
        data = club_preview(club_id.strip(), platform)
    except EAUnavailable as exc:
        raise HTTPException(502, "A EA não respondeu. Tente de novo em instantes.") from exc
    if not data.get("name"):
        raise HTTPException(404, "Clube não encontrado.")
    return {"ok": True, "club": data}
