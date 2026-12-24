"""Copia partidas (dados da EA) de um banco antigo para outro. Não copia contas.

Uso: python scripts/import_matches.py ORIGEM.db URL_DO_DESTINO [--gravar]
Sem --gravar, só mostra o que faria. Partidas que já existem não são alteradas.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, inspect, select  # noqa: E402

from app.db import models  # noqa: E402,F401
from app.db.base import Base  # noqa: E402

MATCH_TABLES = ("matches", "match_payload_archive", "club_matches", "match_team_stats",
                "player_match_stats", "player_match_metrics", "player_match_events")
# cadastros auxiliares: entra só o que ainda não existe
LOOKUP_TABLES = ("clubs", "players", "player_names", "player_aliases", "club_members",
                 "club_member_careers", "club_overall_stats")


def _engine(url: str):
    if "://" not in url:
        url = f"sqlite:///{url}"
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg2://" + url.split("://", 1)[1]
    return create_engine(url)


def copy(source_url: str, target_url: str, write: bool) -> dict[str, int]:
    source, target = _engine(source_url), _engine(target_url)
    added: dict[str, int] = {}
    has = inspect(source)
    tables = Base.metadata.tables
    with source.connect() as src, target.connect() as dst:
        transaction = dst.begin()
        known = set(dst.execute(select(tables["matches"].c.match_id)).scalars())
        for name in (*LOOKUP_TABLES, *MATCH_TABLES):
            if not has.has_table(name):
                continue
            table = tables[name]
            columns = [table.c[c["name"]] for c in has.get_columns(name) if c["name"] in table.c]
            rows = [dict(r._mapping) for r in src.execute(select(*columns))]
            if name in MATCH_TABLES:
                rows = [r for r in rows if r["match_id"] not in known]
            else:
                keys = [c.name for c in table.primary_key]
                existing = set(map(tuple, dst.execute(select(*[table.c[k] for k in keys]))))
                rows = [r for r in rows if tuple(r[k] for k in keys) not in existing]
            if "id" in table.c:  # o destino gera o seu
                rows = [{k: v for k, v in r.items() if k != "id"} for r in rows]
            if rows:
                dst.execute(table.insert(), rows)
            added[name] = len(rows)
        if write:
            transaction.commit()
        else:
            transaction.rollback()
    return added


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--gravar"]
    if len(args) != 2:
        raise SystemExit(__doc__)
    write = "--gravar" in sys.argv
    for table_name, count in copy(args[0], args[1], write).items():
        print(f"{table_name:28} {count:6}")
    print("Gravado." if write else "Simulação: nada foi gravado. Use --gravar.")
