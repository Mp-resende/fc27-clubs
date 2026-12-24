"""Uso: python __main__.py [api|worker|both|sync]"""

from __future__ import annotations

import asyncio
import os
import sys
import threading


def _prepare() -> None:
    from app.db.migrate import upgrade

    upgrade()


def _run_api() -> None:
    import uvicorn

    from app.config import settings

    uvicorn.run("app.api.main:app", host=os.environ.get("SERVER_HOST") or "0.0.0.0",
                port=int(os.environ.get("PORT") or settings.SERVER_PORT))


def _run_worker() -> None:
    from app.worker.scheduler import run_scheduler

    asyncio.run(run_scheduler())


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "both"
    if mode not in ("api", "worker", "both", "sync"):
        raise SystemExit(__doc__)
    _prepare()
    if mode == "sync":
        from app.db.session import SessionLocal
        from app.worker.collect import collect_due

        with SessionLocal() as db:
            print(collect_due(db))
        return
    if mode == "worker":
        return _run_worker()
    if mode == "both":
        threading.Thread(target=_run_worker, daemon=True).start()
    _run_api()


if __name__ == "__main__":
    main()
