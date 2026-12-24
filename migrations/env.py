from logging.config import fileConfig

from alembic import context
from app.db.base import Base
from app.db import models  # noqa: F401
from app.db.session import engine

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)


def run() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Migrações offline não são suportadas.")
    target = config.attributes.get("engine", engine)
    with target.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run()
