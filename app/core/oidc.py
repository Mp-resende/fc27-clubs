"""Autenticação de tarefas agendadas via OIDC do GitHub Actions (sem segredos)."""

from __future__ import annotations

import os

import jwt
from fastapi import Header, HTTPException

ISSUER = "https://token.actions.githubusercontent.com"
AUDIENCE = "upzin-scouts"
_jwks = jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks", cache_keys=True)


def require_actions(authorization: str = Header("")) -> None:
    """Aceita apenas tokens emitidos para a branch main deste repositório."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Token ausente.")
    token = authorization[7:].strip()
    try:
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=AUDIENCE, issuer=ISSUER)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Token inválido.") from exc
    repository = os.environ.get("TASKS_REPOSITORY", "Mp-resende/fc27-clubs")
    if claims.get("repository") != repository or claims.get("ref") != "refs/heads/main":
        raise HTTPException(status_code=403, detail="Origem não autorizada.")
