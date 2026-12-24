"""Consultas ao vivo à EA para quem ainda não tem conta, com cache curto."""

from __future__ import annotations

import threading
import time
from typing import Any

import structlog

from app.config import settings

log = structlog.get_logger(__name__)

PLATFORMS = {"common-gen5": "PS5 / Xbox Series / PC", "common-gen4": "PS4 / Xbox One", "nx": "Switch"}
TTL = 600
_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()


class EAUnavailable(RuntimeError):
    """A EA não respondeu; diferente de "não encontrado"."""


def clean_platform(value: str | None) -> str:
    return value if value in PLATFORMS else "common-gen5"


def make_client(platform: str) -> Any:
    from fc_clubs_api import FC27API

    return FC27API(platform=clean_platform(platform), timeout=settings.EA_TIMEOUT_SECONDS, output="raw")


def _cached(key: str, build: Any) -> Any:
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]
    value = build()
    with _LOCK:
        if len(_CACHE) > 2000:
            _CACHE.clear()
        _CACHE[key] = (now + TTL, value)
    return value


def crest_url(asset: object) -> str | None:
    if not asset or str(asset) == "0":
        return None
    return (
        "https://eafc24.content.easports.com/fifa/fltOnlineAssets/"
        f"24B23FDE-7835-41C2-87A2-F453DFDB2E82/2024/fcweb/crests/256x256/l{asset}.png"
    )


def search_clubs(query: str, platform: str = "common-gen5") -> list[dict[str, Any]]:
    query, platform = query.strip()[:60], clean_platform(platform)
    if len(query) < 2:
        return []

    def build() -> list[dict[str, Any]]:
        try:
            raw = make_client(platform).search_club_by_name(query, all_columns=True) or []
        except Exception as exc:  # noqa: BLE001
            log.warning("ea.search_failed", error=str(exc))
            raise EAUnavailable(str(exc)) from exc
        results = []
        for item in raw if isinstance(raw, list) else []:
            info = item.get("clubInfo") or {}
            club_id = str(item.get("clubId") or info.get("clubId") or "")
            if not club_id.isdigit():
                continue
            kit = info.get("customKit") or {}
            results.append(
                {
                    "club_id": club_id,
                    "platform": platform,
                    "name": item.get("clubName") or info.get("name") or f"Clube {club_id}",
                    "division": item.get("currentDivision"),
                    "wins": item.get("wins"),
                    "ties": item.get("ties"),
                    "losses": item.get("losses"),
                    "games": item.get("gamesPlayed"),
                    "crest_url": crest_url(info.get("teamId") or kit.get("crestAssetId")),
                }
            )
        return results

    return _cached(f"s:{platform}:{query.lower()}", build)


def club_preview(club_id: str, platform: str = "common-gen5") -> dict[str, Any]:
    """Dados reais do clube (sem gravar): nome, escudo, temporada e últimos jogos."""
    platform = clean_platform(platform)
    if not club_id.isdigit() or len(club_id) > 12:
        return {}

    def build() -> dict[str, Any]:
        client = make_client(platform)
        matches: list[dict[str, Any]] = []
        failures = 0
        for kind in ("leagueMatch", "playoffMatch", "friendlyMatch"):
            try:
                matches += client.get_club_matches(club_id, kind, 10) or []
            except Exception as exc:  # noqa: BLE001
                failures += 1
                log.warning("ea.matches_failed", kind=kind, error=str(exc))
        if failures == 3:
            raise EAUnavailable("sem resposta da EA")
        data: dict[str, Any] = {"club_id": club_id, "platform": platform, "name": None,
                                "crest_url": None, "matches": [], "overall": None}
        for raw in sorted(matches, key=lambda m: int(m.get("timestamp") or 0), reverse=True):
            clubs = raw.get("clubs") or {}
            mine = clubs.get(club_id)
            if not mine:
                continue
            other_id = next((c for c in clubs if c != club_id), None)
            other = clubs.get(other_id) or {}
            details = mine.get("details") or {}
            data["name"] = data["name"] or details.get("name")
            data["crest_url"] = data["crest_url"] or crest_url(details.get("teamId"))
            data["matches"].append(
                {
                    "timestamp": int(raw.get("timestamp") or 0),
                    "goals_for": int(mine.get("goals") or 0),
                    "goals_against": int(other.get("goals") or 0),
                    "opponent": (other.get("details") or {}).get("name") or other_id,
                }
            )
        try:
            overall = client.get_club_overall_stats(club_id)
            if isinstance(overall, list) and overall:
                data["overall"] = overall[0]
        except Exception as exc:  # noqa: BLE001
            log.warning("ea.overall_failed", error=str(exc))
        if not data["name"]:
            try:
                info = client.get_club_details(club_id) or {}
                entry = info.get(club_id) or {}
                data["name"] = entry.get("name")
                data["crest_url"] = data["crest_url"] or crest_url(entry.get("teamId"))
            except Exception as exc:  # noqa: BLE001
                log.warning("ea.details_failed", error=str(exc))
        return data

    return _cached(f"c:{platform}:{club_id}", build)
