"""Testes das funcionalidades inspiradas no SpotXI: Telemetria, Perfil de Atleta e Busca."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.api.main import app
from app.core.player_analytics import calculate_performance_score
from app.db.base import Base
from app.db.models import Club, Match, Player, PlayerMatchStats, PlayerName


def test_calculate_performance_score_forward():
    # Atacante com 30 jogos, 25 gols, 10 assistências, rating 7.8
    stats = {
        "goals": 25,
        "assists": 10,
        "tackles_made": 5,
        "saves": 0,
        "avg_rating": 7.8,
    }
    score = calculate_performance_score("ST", stats, matches=30)
    assert 70.0 <= score <= 99.9


def test_calculate_performance_score_midfielder():
    # Médio com 25 jogos, 5 gols, 20 assistências, 40 desarmes, rating 7.5
    stats = {
        "goals": 5,
        "assists": 20,
        "tackles_made": 40,
        "saves": 0,
        "avg_rating": 7.5,
    }
    score = calculate_performance_score("CAM", stats, matches=25)
    assert 65.0 <= score <= 99.9


def test_calculate_performance_score_unqualified():
    # Atleta com menos de 20 jogos recebe penalidade de confiança
    stats = {"goals": 10, "assists": 5, "avg_rating": 9.0}
    score_5_games = calculate_performance_score("ST", stats, matches=5)
    score_25_games = calculate_performance_score("ST", stats, matches=25)
    assert score_5_games < score_25_games


