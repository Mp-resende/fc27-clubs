"""Aplica as migrações na inicialização (Alembic é a fonte da verdade)."""

from __future__ import annotations

import pathlib

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine

ROOT = pathlib.Path(__file__).resolve().parents[2]


def upgrade(engine: Engine | None = None) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.attributes["configure_logger"] = False
    if engine is not None:
        config.attributes["engine"] = engine
    command.upgrade(config, "head")
