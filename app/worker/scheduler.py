"""Laço de coleta dentro do processo do site (reforçado pelo agendador externo)."""

from __future__ import annotations

import asyncio

import structlog

from app.config import settings
from app.db.session import SessionLocal
from app.worker.backup import create_backup
from app.worker.collect import collect_due

log = structlog.get_logger(__name__)


def _cycle() -> None:
    with SessionLocal() as db:
        collect_due(db)


async def run_scheduler(interval: int = 60) -> None:
    last_backup = 0.0
    while True:
        try:
            await asyncio.to_thread(_cycle)
            now = asyncio.get_running_loop().time()
            if not settings.DATABASE_URL and now - last_backup >= settings.BACKUP_INTERVAL_SECONDS:
                await asyncio.to_thread(create_backup)
                last_backup = now
        except Exception as exc:  # noqa: BLE001 - o laço nunca pode morrer
            log.error("scheduler.cycle_error", error=str(exc))
        await asyncio.sleep(interval)
