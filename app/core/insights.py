"""Análises do time ativo: TOTW, entrosamento, radar do jogador e adversário.

Só usa números que a EA entrega. Quando não há dado suficiente, diz quanto falta.
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import combinations
from typing import Any

from sqlalchemy.orm import Session

from app.core.analytics import position_group
from app.core.player_analytics import calculate_performance_score
from app.db.models import PlayerMatchMetrics, PlayerMatchStats

MIN_TOTW_MATCHES = 3
MIN_TOGETHER = 3
MIN_RADAR_MATCHES = 3
# 3-1-4-2: goleiro, 3 defensores, 5 meio-campistas (1 volante), 2 atacantes
FORMATION = (("GK", 1), ("DEF", 3), ("MID", 5), ("FWD", 2))


def team_stats(db: Session, club_id: str, rows: list) -> list[PlayerMatchStats]:
    ids = [m.match_id for _, m in rows]
    if not ids:
        return []
    return (
        db.query(PlayerMatchStats)
        .filter(
            PlayerMatchStats.club_id == club_id,
            PlayerMatchStats.match_id.in_(ids),
            PlayerMatchStats.seconds_played > 0,
        )
        .all()
    )


def _summaries(stats: list[PlayerMatchStats]) -> list[dict[str, Any]]:
    grouped: dict[str, list[PlayerMatchStats]] = {}
    for stat in stats:
        grouped.setdefault(stat.player_key, []).append(stat)
    players = []
    for key, items in grouped.items():
        ratings = [s.rating for s in items if s.rating is not None]
        groups = Counter(position_group(s.position) for s in items)
        total = {
            "goals": sum(s.goals or 0 for s in items),
            "assists": sum(s.assists or 0 for s in items),
            "tackles_made": sum(s.tackles_made or 0 for s in items),
            "saves": sum(s.saves or 0 for s in items),
            "avg_rating": round(statistics.fmean(ratings), 2) if ratings else 6.0,
        }
        position = groups.most_common(1)[0][0]
        score_position = {"GK": "gk", "DEF": "def", "MID": "mid", "FWD": "forward"}.get(position, "mid")
        players.append(
            {
                "player_key": key,
                "name": items[-1].playername,
                "group": position,
                "matches": len(items),
                "moms": sum(s.is_mom or 0 for s in items),
                "score": calculate_performance_score(score_position, total, len(items)),
                **total,
            }
        )
    return players


def totw(db: Session, club_id: str, rows: list, days: int = 7) -> dict[str, Any]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    week = [(cm, m) for cm, m in rows if m.played_at >= cutoff]
    period = f"últimos {days} dias"
    if len(week) < MIN_TOTW_MATCHES:
        week, period = rows[:10], "últimos jogos registrados"
    if len(week) < MIN_TOTW_MATCHES:
        return {"ready": False, "missing": MIN_TOTW_MATCHES - len(week)}
    players = sorted(
        _summaries(team_stats(db, club_id, week)),
        key=lambda p: (p["avg_rating"], p["score"]),
        reverse=True,
    )
    lines = []
    for group, size in FORMATION:
        chosen = [p for p in players if p["group"] == group][:size]
        lines.append({"group": group, "size": size, "players": chosen})
    picked = [p for line in lines for p in line["players"]]
    star = max(picked, key=lambda p: (p["avg_rating"], p["goals"] + p["assists"]), default=None)
    return {"ready": bool(picked), "missing": 0, "lines": lines, "star": star, "period": period,
            "matches": len(week)}


def chemistry(db: Session, club_id: str, rows: list) -> dict[str, Any]:
    """Duplas e panelinhas (5 jogadores) que mais vencem juntas."""
    wins = {m.match_id: bool(cm.is_win) for cm, m in rows}
    rosters: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for stat in team_stats(db, club_id, rows):
        if (stat.seconds_played or 0) >= 900:
            rosters.setdefault(stat.match_id, set()).add(stat.player_key)
            names[stat.player_key] = stat.playername

    def rank(size: int, top: int) -> list[dict[str, Any]]:
        played: Counter = Counter()
        won: Counter = Counter()
        for match_id, roster in rosters.items():
            for combo in combinations(sorted(roster), size):
                played[combo] += 1
                won[combo] += wins[match_id]
        ranked = sorted(
            (c for c, n in played.items() if n >= MIN_TOGETHER),
            key=lambda c: (won[c] / played[c], played[c]),
            reverse=True,
        )
        result: list[dict[str, Any]] = []
        for combo in ranked:
            # evita listar variações quase iguais do mesmo grupo
            if size > 2 and any(len(set(combo) & set(r["keys"])) >= size - 1 for r in result):
                continue
            result.append(
                {
                    "keys": combo,
                    "names": [names[k] for k in combo],
                    "matches": played[combo],
                    "wins": won[combo],
                    "rate": round(100 * won[combo] / played[combo]),
                }
            )
            if len(result) == top:
                break
        return result

    duos = rank(2, 8)
    lineups = rank(5, 5)
    return {"duos": duos, "lineups": lineups, "missing": max(0, MIN_TOGETHER - len(rosters)),
            "matches": len(rosters)}


def _scale(value: float, best: float) -> int:
    return max(0, min(99, round(99 * value / best)))


def radar(db: Session, club_id: str, rows: list, player_key: str) -> dict[str, Any]:
    """Seis eixos de 0 a 99. ``value=None`` significa sem dado suficiente."""
    stats = [s for s in team_stats(db, club_id, rows) if s.player_key == player_key]
    n = len(stats)
    axes: list[dict[str, Any]] = []

    def axis(name: str, value: int | None, hint: str) -> None:
        axes.append({"name": name, "value": value, "hint": hint})

    enough = n >= MIN_RADAR_MATCHES
    need = f"faltam {MIN_RADAR_MATCHES - n} jogo(s)" if not enough else ""
    goals = sum(s.goals or 0 for s in stats)
    shots = sum(s.shots or 0 for s in stats)
    assists = sum(s.assists or 0 for s in stats)
    passes = sum(s.passes_made or 0 for s in stats)
    attempts = sum(s.pass_attempts or 0 for s in stats)
    tackles = sum(s.tackles_made or 0 for s in stats)
    tackle_try = sum(s.tackle_attempts or 0 for s in stats)

    if enough and shots >= 3:
        axis("Finalização", round(0.6 * _scale(goals / n, 1.5) + 0.4 * _scale(goals / shots, 0.6)),
             "gols por jogo e aproveitamento dos chutes")
    else:
        axis("Finalização", None, need or "precisa de ao menos 3 chutes")
    if enough and attempts >= 20:
        axis("Criação", round(0.6 * _scale(assists / n, 1.2) + 0.4 * _scale(passes / attempts, 0.95)),
             "assistências por jogo e passes certos")
    else:
        axis("Criação", None, need or "poucos passes registrados")
    if enough and tackle_try >= 5:
        axis("Defesa", round(0.6 * _scale(tackles / n, 4) + 0.4 * _scale(tackles / tackle_try, 0.5)),
             "desarmes por jogo e taxa de acerto")
    else:
        axis("Defesa", None, need or "poucas tentativas de desarme")

    # Duelos e recuperações só vêm nos eventos de liga e playoff
    metrics = (
        db.query(PlayerMatchMetrics)
        .filter(PlayerMatchMetrics.player_key == player_key,
                PlayerMatchMetrics.match_id.in_([s.match_id for s in stats]))
        .all()
    ) if stats else []
    duels = [
        (m.aerial_duels_won_attacking or 0) + (m.aerial_duels_won_defending or 0)
        + (m.interceptions or 0)
        for m in metrics
        if any(v is not None for v in (m.aerial_duels_won_attacking, m.interceptions))
    ]
    if len(duels) >= MIN_RADAR_MATCHES:
        axis("Físico", _scale(statistics.fmean(duels), 5), "duelos aéreos ganhos e interceptações")
    else:
        axis("Físico", None, "precisa de 3 jogos de liga ou playoff")

    close = {m.match_id: cm.goals_for or 0 for cm, m in rows
             if abs((cm.goals_for or 0) - (cm.goals_against or 0)) <= 1}
    involved = sum((s.goals or 0) + (s.assists or 0) for s in stats if s.match_id in close)
    team_goals = sum(close[s.match_id] for s in stats if s.match_id in close)
    if enough and team_goals >= 4:
        axis("Decisão", _scale(involved / team_goals, 0.75), "participação em gols de jogos apertados")
    else:
        axis("Decisão", None, need or "poucos jogos apertados com gols")

    ratings = [s.rating for s in stats if s.rating is not None]
    if len(ratings) >= 5:
        axis("Regularidade", _scale(max(0.0, 2.0 - statistics.pstdev(ratings)), 1.8),
             "o quanto a nota varia de um jogo para outro")
    else:
        axis("Regularidade", None, f"faltam {5 - len(ratings)} jogo(s) com nota")
    return {"axes": axes, "matches": n}


def radar_points(axes: list[dict[str, Any]], radius: float = 90) -> list[tuple[float, float]]:
    import math

    points = []
    for i, item in enumerate(axes):
        angle = math.pi * 2 * i / len(axes) - math.pi / 2
        r = radius * (item["value"] or 0) / 99
        points.append((round(r * math.cos(angle), 1), round(r * math.sin(angle), 1)))
    return points


def opponent_threats(db: Session, opponent_id: str) -> list[dict[str, Any]]:
    """Destaques do adversário em tudo que já coletamos dele."""
    stats = (
        db.query(PlayerMatchStats)
        .filter(PlayerMatchStats.club_id == opponent_id, PlayerMatchStats.seconds_played > 0)
        .all()
    )
    return sorted(
        _summaries(stats), key=lambda p: (p["goals"] + p["assists"], p["avg_rating"]), reverse=True
    )[:5]
