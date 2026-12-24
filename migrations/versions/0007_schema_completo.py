"""Esquema completo, idempotente: cria o que falta, nunca apaga nada.

Funciona em banco vazio (SQLite ou PostgreSQL), em bancos criados por
``create_all`` e em bancos marcados com uma revisão antiga e tabelas novas.
"""

from alembic import op
from sqlalchemy import inspect

from migrations.snapshot_0007 import Base

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    existing = set(inspect(conn).get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            table.create(conn)
            continue
        present = {c["name"] for c in inspect(conn).get_columns(table.name)}
        added = set()
        for column in table.columns:
            if column.name in present:
                continue
            copy = column._copy()
            copy.foreign_keys.clear()
            copy.constraints.clear()
            # colunas novas precisam aceitar linhas antigas
            if copy.server_default is None:
                copy.nullable = True
                if column.default is not None and column.default.is_scalar:
                    copy.server_default = None
            op.add_column(table.name, copy)
            if column.default is not None and column.default.is_scalar:
                conn.execute(table.update().values({column.name: column.default.arg}))
            added.add(column.name)
        for index in table.indexes:
            if added & {c.name for c in index.columns}:
                index.create(conn, checkfirst=True)


def downgrade() -> None:
    """Sem downgrade destrutivo: a versão anterior do app funciona com as colunas extras."""
