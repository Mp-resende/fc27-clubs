"""Migrações em banco vazio (SQLite e PostgreSQL) e em banco antigo com dados."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, inspect, text

from app.db import migrate
from app.db.base import Base
from app.db import models  # noqa: F401


def _check(engine) -> None:
    inspector = inspect(engine)
    for table in Base.metadata.sorted_tables:
        assert inspector.has_table(table.name), table.name
        have = {c["name"] for c in inspector.get_columns(table.name)}
        assert {c.name for c in table.columns} <= have, table.name


def test_empty_sqlite(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'novo.db'}")
    migrate.upgrade(engine)
    migrate.upgrade(engine)  # rodar de novo não muda nada
    _check(engine)


def test_old_database_keeps_matches(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'antigo.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('0004')"))
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255), "
                          "password_hash VARCHAR(255), salt VARCHAR(64), plan_tier VARCHAR(20), "
                          "created_at VARCHAR(32), updated_at VARCHAR(32))"))
        conn.execute(text("INSERT INTO users (id, email) VALUES (1, 'a@b.co')"))
    migrate.upgrade(engine)
    _check(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT email FROM users")).scalar() == "a@b.co"


@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="sem PostgreSQL de teste")
def test_empty_postgres():
    engine = create_engine(os.environ["TEST_POSTGRES_URL"])
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    migrate.upgrade(engine)
    migrate.upgrade(engine)
    _check(engine)
    engine.dispose()


def test_import_matches_is_idempotent(tmp_path, sample_match_raw):
    from sqlalchemy.orm import Session

    from app.db.models import Match
    from app.worker.ingestor import ingest
    from scripts.import_matches import copy

    class Client:
        def get_club_matches(self, club_id, match_type, count=10):
            return [sample_match_raw] if match_type == "friendlyMatch" else []

    source, target = str(tmp_path / "a.db"), str(tmp_path / "b.db")
    for path in (source, target):
        migrate.upgrade(create_engine(f"sqlite:///{path}"))
    with Session(create_engine(f"sqlite:///{source}")) as db:
        ingest("682077", db, Client(), "test", platform="common-gen5")
    assert copy(source, target, write=False)["matches"] == 1
    assert copy(source, target, write=True)["matches"] == 1
    assert copy(source, target, write=True)["matches"] == 0
    with Session(create_engine(f"sqlite:///{target}")) as db:
        assert db.query(Match).count() == 1
