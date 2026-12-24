from __future__ import annotations

import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db, get_optional_user
from app.api.main import app
from app.db import models  # noqa: F401 – register all ORM models
from app.db.base import Base
from app.db.models import Match, MatchClassification, User
from app.worker.ingestor import ingest

PARSER_VERSION = "parser-3.0"
CLUB_ID = "900001"
MATCH_ID = "1000000000001"
SECOND_MATCH_ID = "1000000000002"


@pytest.fixture()
def db_engine():  # type: ignore[no-untyped-def]
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)


@pytest.fixture()
def session_factory(db_engine):  # type: ignore[no-untyped-def]
    return sessionmaker(bind=db_engine, autoflush=False, autocommit=False)


@pytest.fixture()
def two_match_client(sample_match_raw: dict):  # type: ignore[no-untyped-def]
    second = json.loads(json.dumps(sample_match_raw))
    second["matchId"] = SECOND_MATCH_ID

    class _Client:
        def get_club_matches(
            self, club_id: str, match_type: str, count: int
        ) -> list[dict[str, object]]:
            return [sample_match_raw, second]

    return _Client()


@pytest.fixture()
def db_with_data(session_factory, ea_client_mock):  # type: ignore[no-untyped-def]
    session: Session = session_factory()
    ingest(CLUB_ID, session, ea_client_mock, PARSER_VERSION)  # type: ignore[arg-type]
    session.close()

    def _override():  # type: ignore[no-untyped-def]
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def _fake_user() -> User:
        return User(
            id=1,
            email="test_champ@example.com",
            password_hash="x",
            salt="y",
            plan_tier="pro",
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_optional_user] = _fake_user
    yield
    app.dependency_overrides.clear()


@pytest.fixture()
def db_with_two_matches(session_factory, two_match_client):  # type: ignore[no-untyped-def]
    session: Session = session_factory()
    ingest(CLUB_ID, session, two_match_client, PARSER_VERSION)  # type: ignore[arg-type]
    assert session.query(Match).count() == 2
    session.close()

    def _override():  # type: ignore[no-untyped-def]
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def _fake_user() -> User:
        return User(
            id=1,
            email="test_champ@example.com",
            password_hash="x",
            salt="y",
            plan_tier="pro",
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )

    app.dependency_overrides[get_db] = _override
    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_optional_user] = _fake_user
    yield
    app.dependency_overrides.clear()


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _create_championship(
    client: AsyncClient,
    name: str = "Liga dos Amigos",
    championship_format: str = "league",
) -> dict:
    response = await client.post(
        "/api/v1/championships",
        json={"name": name, "format": championship_format, "status": "active"},
    )
    assert response.status_code == 201, response.text
    return response.json()










@pytest.mark.asyncio
async def test_classification_unknown_championship_returns_404(
    db_with_data: None,
) -> None:
    async with _client() as client:
        response = await client.post(
            f"/api/v1/matches/{MATCH_ID}/classification",
            json={"championship_id": 9999},
        )
        assert response.status_code == 404

        bulk = await client.post(
            "/api/v1/matches/bulk-classify",
            json={"match_ids": [MATCH_ID], "championship_id": 9999},
        )
        assert bulk.status_code == 404




