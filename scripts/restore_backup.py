"""Restaura um backup cifrado em um banco SEPARADO e confere as contagens.

Uso: python scripts/restore_backup.py ARQUIVO CHAVE_PRIVADA URL_DO_BANCO_VAZIO
Ex.: python scripts/restore_backup.py backup.bin ../chave.pem sqlite:///data/restaurado.db
"""

from __future__ import annotations

import base64
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, func, select, text  # noqa: E402

from app.core.dump import decrypt  # noqa: E402
from app.db import models  # noqa: E402,F401
from app.db.base import Base  # noqa: E402


def _decode(value: object) -> object:
    if isinstance(value, dict) and set(value) == {"__b64__"}:
        return base64.b64decode(value["__b64__"])
    return value


def restore(payload: dict, url: str) -> dict[str, tuple[int, int]]:
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg2://" + url.split("://", 1)[1]
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    result: dict[str, tuple[int, int]] = {}
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            rows = payload["tables"].get(table.name)
            if rows is None:
                continue
            if conn.scalar(select(func.count()).select_from(table)):
                raise SystemExit(f"Destino não está vazio ({table.name}). Use um banco novo.")
            if rows:
                columns = set(table.columns.keys())
                conn.execute(table.insert(), [{k: _decode(v) for k, v in r.items() if k in columns} for r in rows])
            result[table.name] = (len(rows), conn.scalar(select(func.count()).select_from(table)))
        if engine.dialect.name == "postgresql":
            for table in Base.metadata.sorted_tables:
                if "id" in table.columns and table.columns["id"].type.python_type is int:
                    conn.execute(text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}','id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table.name}),0)+1, false)"
                    ))
    return result


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    blob_path, key_path, url = sys.argv[1:]
    payload = decrypt(pathlib.Path(blob_path).read_bytes(), pathlib.Path(key_path).read_bytes())
    print("origem:", payload["meta"])
    result = restore(payload, url)
    for name, (expected, got) in result.items():
        print(f"{name:28} {expected:>7} -> {got:>7} {'OK' if expected == got else 'DIFERENTE'}")
    if any(a != b for a, b in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
