"""Cópia lógica e cifrada do banco (SQLite ou PostgreSQL)."""

from __future__ import annotations

import base64
import gzip
import json
import os
import pathlib
from datetime import datetime, timezone

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

PUBLIC_KEY_PATH = pathlib.Path(__file__).resolve().parents[1] / "backup_public.pem"
MAGIC = b"UPZBK1"
_OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
# Sessões ativas não são restauradas: quem usa o site entra de novo.
SKIP_TABLES = {"user_sessions"}


def _encode(value: object) -> object:
    if isinstance(value, (bytes, memoryview)):
        return {"__b64__": base64.b64encode(bytes(value)).decode()}
    return value


def dump_database(engine: Engine) -> dict[str, object]:
    host = engine.url.host or ""
    tables: dict[str, list[dict[str, object]]] = {}
    with engine.connect() as conn:
        for name in inspect(conn).get_table_names():
            if name in SKIP_TABLES:
                continue
            rows = conn.execute(text(f'SELECT * FROM "{name}"')).mappings()
            tables[name] = [{k: _encode(v) for k, v in row.items()} for row in rows]
    return {
        "meta": {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "dialect": engine.dialect.name,
            # só o domínio do provedor (ex.: "neon.tech"), nunca credenciais
            "host_suffix": ".".join(host.split(".")[-2:]) if "." in host else ("interno" if host else ""),
        },
        "tables": tables,
    }


def encrypt(payload: dict[str, object], public_pem: bytes | None = None) -> bytes:
    public = serialization.load_pem_public_key(public_pem or PUBLIC_KEY_PATH.read_bytes())
    key, nonce = AESGCM.generate_key(256), os.urandom(12)
    plain = gzip.compress(json.dumps(payload, ensure_ascii=False, default=str).encode())
    wrapped = public.encrypt(key, _OAEP)  # type: ignore[union-attr]
    return MAGIC + len(wrapped).to_bytes(2, "big") + wrapped + nonce + AESGCM(key).encrypt(nonce, plain, MAGIC)


def decrypt(blob: bytes, private_pem: bytes) -> dict[str, object]:
    if blob[:6] != MAGIC:
        raise ValueError("Arquivo não é um backup do Upzin Scouts.")
    private = serialization.load_pem_private_key(private_pem, password=None)
    size = int.from_bytes(blob[6:8], "big")
    wrapped, nonce, body = blob[8:8 + size], blob[8 + size:20 + size], blob[20 + size:]
    key = private.decrypt(wrapped, _OAEP)  # type: ignore[union-attr]
    return json.loads(gzip.decompress(AESGCM(key).decrypt(nonce, body, MAGIC)))
