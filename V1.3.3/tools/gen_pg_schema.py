"""Génère le schéma PostgreSQL miroir (server/sync_server/sql/0002_mirror.sql).

Le miroir reprend, pour chaque table synchronisée : colonnes (hors colonnes exclues),
clé primaire, NOT NULL, contraintes UNIQUE simples et clés étrangères entre tables
synchronisées. Les identifiants viennent des postes (jamais générés par le serveur).

Génère aussi 0003_seed.sql : les données de départ communes à tous les postes (catégories,
moyens de paiement), créées par les migrations de l'application. Le serveur doit les connaître
AVANT toute synchronisation, sinon il refuse tout ce qui les référence (produit d'une catégorie,
paiement d'un moyen de paiement) quand aucun poste ne les lui a jamais envoyées.

Usage (racine du projet) :
    python -m tools.gen_pg_schema           # réécrit le fichier
    python -m tools.gen_pg_schema --check   # échoue s'il n'est plus à jour
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from app.core.database import discover
from app.core.sync_spec import (
    SNAPSHOT_ORDER_0005,
    SYNC_TABLES,
    SYNC_TABLES_0008,
    synced_columns,
)

SQL_DIR = Path(__file__).resolve().parents[1] / "server" / "sync_server" / "sql"
TARGET = SQL_DIR / "0002_mirror.sql"
SEED_TARGET = SQL_DIR / "0003_seed.sql"
DELTA_TARGET = SQL_DIR / "0004_actes.sql"
BASE_VERSIONS = {1, 2, 3, 4}
VERSIONS_0004 = {1, 2, 3, 4, 5, 6, 7}

HEADER = """\
-- Schéma miroir PostgreSQL des tables synchronisées.
-- FICHIER GÉNÉRÉ par `python -m tools.gen_pg_schema` : ne pas modifier à la main.
--
-- Les contraintes CHECK et les triggers d'immuabilité restent côté poste (SQLite) : le
-- serveur stocke fidèlement ce que les postes valident. Les clés étrangères vers les tables
-- non synchronisées (users.role_id -> roles) ne sont pas reprises.

"""


def _q(name: str) -> str:
    return f'"{name}"'


def _table_ddl(conn: sqlite3.Connection, table: str) -> str:
    info = list(conn.execute(f"PRAGMA table_info({table})"))
    keep = set(synced_columns(table, [r[1] for r in info]))
    lines: list[str] = []
    for _cid, name, ctype, notnull, _default, pk in info:
        if name not in keep:
            continue
        pg_type = "BIGINT" if ctype.upper() == "INTEGER" else "TEXT"
        suffix = " PRIMARY KEY" if pk else (" NOT NULL" if notnull else "")
        lines.append(f"    {_q(name)} {pg_type}{suffix}")
    # UNIQUE simples (hors index partiels et hors clé primaire)
    for _seq, idx_name, _u, origin, partial in conn.execute(f"PRAGMA index_list({table})"):
        if origin != "u" or partial:
            continue
        cols = [r[2] for r in conn.execute(f"PRAGMA index_info({idx_name})")]
        if all(c in keep for c in cols):
            joined = ", ".join(_q(c) for c in cols)
            lines.append(
                f"    CONSTRAINT {_q(table + '_' + '_'.join(cols) + '_key')} UNIQUE ({joined})"
            )
    # Clés étrangères entre tables synchronisées
    for fk in conn.execute(f"PRAGMA foreign_key_list({table})"):
        ref_table, from_col, to_col = fk[2], fk[3], fk[4]
        if ref_table in SYNC_TABLES and from_col in keep:
            lines.append(
                f"    CONSTRAINT {_q(table + '_' + from_col + '_fkey')} "
                f"FOREIGN KEY ({_q(from_col)}) REFERENCES {_q(ref_table)} ({_q(to_col)})"
            )
    body = ",\n".join(lines)
    return f"CREATE TABLE {_q(table)} (\n{body}\n);\n"


def generate() -> str:
    conn = sqlite3.connect(":memory:")
    for migration in discover():
        if migration.version in BASE_VERSIONS:
            conn.executescript(migration.sql)
    return HEADER + "\n".join(_table_ddl(conn, t) for t in SNAPSHOT_ORDER_0005)


DELTA_HEADER = """\
-- Actes et produits sans lot (migration 0007 des postes) : tables et colonne ajoutées au miroir.
-- FICHIER GÉNÉRÉ par `python -m tools.gen_pg_schema` : ne pas modifier à la main.
-- Le miroir 0002 est déjà déployé : on ne le modifie jamais, on ajoute une migration.

ALTER TABLE "products" ADD COLUMN "suivi_lot" BIGINT NOT NULL DEFAULT 1;

"""


def generate_delta() -> str:
    conn = sqlite3.connect(":memory:")
    for migration in discover():
        if migration.version in VERSIONS_0004:
            conn.executescript(migration.sql)
    return DELTA_HEADER + "\n".join(_table_ddl(conn, t) for t in SYNC_TABLES_0008)


def _literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


SEED_HEADER = """\
-- Données de départ communes à tous les postes (créées par les migrations de l'application).
-- FICHIER GÉNÉRÉ par `python -m tools.gen_pg_schema` : ne pas modifier à la main.
-- `ON CONFLICT DO NOTHING` : ne jamais écraser une valeur modifiée depuis par un poste.
-- Rejouable sans risque à tout moment.

"""


def generate_seed() -> str:
    conn = sqlite3.connect(":memory:")
    for migration in discover():
        if migration.version in BASE_VERSIONS:
            conn.executescript(migration.sql)
    parts = [SEED_HEADER]
    for table in SNAPSHOT_ORDER_0005:
        info = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        columns = synced_columns(table, info)
        rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY id").fetchall()
        if not rows:
            continue
        values = ",\n".join("    (" + ", ".join(_literal(v) for v in row) + ")" for row in rows)
        names = ", ".join(_q(c) for c in columns)
        parts.append(
            f'INSERT INTO {_q(table)} ({names}) VALUES\n{values}\nON CONFLICT ("id") DO NOTHING;\n'
        )
    return "\n".join(parts)


def main() -> int:
    targets = (
        (TARGET, generate()),
        (SEED_TARGET, generate_seed()),
        (DELTA_TARGET, generate_delta()),
    )
    if "--check" in sys.argv:
        stale = [
            t.name for t, sql in targets if not t.exists() or t.read_text(encoding="utf-8") != sql
        ]
        if stale:
            print(f"{', '.join(stale)} : plus à jour, relancez `python -m tools.gen_pg_schema`.")
            return 1
        print("Schéma et données de départ à jour.")
        return 0
    for target, sql in targets:
        target.write_text(sql, encoding="utf-8", newline="\n")
        print(f"Écrit : {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
