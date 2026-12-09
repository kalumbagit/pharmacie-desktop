"""Génère app/migrations/0005_sync.sql (triggers de capture des changements).

Usage (depuis la racine du projet) :
    python -m tools.gen_sync_sql            # réécrit app/migrations/0005_sync.sql
    python -m tools.gen_sync_sql --check    # échoue si le fichier n'est plus à jour

Le schéma de référence est celui des migrations 0001 à 0004. Si une migration ultérieure
ajoute une colonne à une table synchronisée, créez une NOUVELLE migration qui supprime et
recrée les triggers `sync_*` de cette table (une migration appliquée ne se modifie jamais).
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from app.core.database import MIGRATIONS_DIR, discover
from app.core.sync_spec import (
    APPEND_ONLY,
    DELETABLE,
    SYNC_TABLES_0005,
    SYNC_TABLES_0008,
    synced_columns,
)

TARGET = MIGRATIONS_DIR / "0005_sync.sql"
TARGET_0008 = MIGRATIONS_DIR / "0008_sync_actes.sql"
BASE_VERSIONS = {1, 2, 3, 4}
VERSIONS_0008 = {1, 2, 3, 4, 5, 6, 7}

HEADER_0008 = """\
-- Migration 0008 : synchronisation des actes et des produits sans lot.
-- FICHIER GÉNÉRÉ par `python -m tools.gen_sync_sql` : ne pas modifier à la main.
--
-- * `products` a gagné la colonne `suivi_lot` (migration 0007) : ses triggers de capture sont
--   recréés pour l'inclure dans ce qui est envoyé.
-- * `services` et `sale_service_lines` rejoignent la synchronisation.

DROP TRIGGER sync_products_ai;
DROP TRIGGER sync_products_au;

"""

HEADER = """\
-- Migration 0005 : préparation de la synchronisation (poste local -> serveur).
-- FICHIER GÉNÉRÉ par `python -m tools.gen_sync_sql` : ne pas modifier à la main.
--
-- * sync_state  : identité du poste, état de synchronisation (une seule ligne).
-- * sync_outbox : journal ordonné des changements à envoyer au serveur.
-- * triggers sync_* : copient chaque changement des tables synchronisées dans le
--   journal, tant que la synchronisation est activée (`enabled = 1`) et que le poste
--   n'est pas en train d'appliquer des données reçues (`applying = 0`).

CREATE TABLE sync_state (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    enabled          INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    applying         INTEGER NOT NULL DEFAULT 0 CHECK (applying IN (0, 1)),
    device_code      TEXT,
    role             TEXT CHECK (role IN ('CLINIQUE', 'ADMIN')),
    id_offset        INTEGER NOT NULL DEFAULT 0,
    last_pulled_seq  INTEGER NOT NULL DEFAULT 0,
    enrolled_at      TEXT
);

INSERT INTO sync_state (id) VALUES (1);

CREATE TABLE sync_outbox (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name  TEXT NOT NULL,
    row_id      INTEGER NOT NULL,
    op          TEXT NOT NULL CHECK (op IN ('I', 'U', 'D')),
    payload     TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    sent_at     TEXT
);

CREATE INDEX idx_sync_outbox_pending ON sync_outbox (seq) WHERE sent_at IS NULL;

"""

ACTIVE = "(SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)"


def _json_object(prefix: str, columns: list[str]) -> str:
    pairs = ",\n            ".join(f"'{c}', {prefix}.{c}" for c in columns)
    return f"json_object(\n            {pairs}\n        )"


def _triggers(table: str, columns: list[str]) -> str:
    out = [f"-- {table}"]
    out.append(
        f"CREATE TRIGGER sync_{table}_ai AFTER INSERT ON {table}\n"
        f"WHEN {ACTIVE}\n"
        "BEGIN\n"
        "    INSERT INTO sync_outbox (table_name, row_id, op, payload)\n"
        f"    VALUES ('{table}', NEW.id, 'I', {_json_object('NEW', columns)});\n"
        "END;\n"
    )
    if table not in APPEND_ONLY:
        changed = " OR\n      ".join(f"NEW.{c} IS NOT OLD.{c}" for c in columns if c != "id")
        of_cols = ", ".join(c for c in columns if c != "id")
        out.append(
            f"CREATE TRIGGER sync_{table}_au AFTER UPDATE OF {of_cols} ON {table}\n"
            f"WHEN {ACTIVE} AND (\n      {changed}\n)\n"
            "BEGIN\n"
            "    INSERT INTO sync_outbox (table_name, row_id, op, payload)\n"
            f"    VALUES ('{table}', NEW.id, 'U', {_json_object('NEW', columns)});\n"
            "END;\n"
        )
    if table in DELETABLE:
        out.append(
            f"CREATE TRIGGER sync_{table}_ad AFTER DELETE ON {table}\n"
            f"WHEN {ACTIVE}\n"
            "BEGIN\n"
            "    INSERT INTO sync_outbox (table_name, row_id, op, payload)\n"
            f"    VALUES ('{table}', OLD.id, 'D', json_object('id', OLD.id));\n"
            "END;\n"
        )
    return "\n".join(out)


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    if not columns:
        raise SystemExit(f"Table inconnue : {table}")
    return synced_columns(table, columns)


def _schema(versions: set[int]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    for migration in discover():
        if migration.version in versions:
            conn.executescript(migration.sql)
    return conn


def generate() -> str:
    conn = _schema(BASE_VERSIONS)
    parts = [HEADER]
    for table in SYNC_TABLES_0005:
        parts.append(_triggers(table, _columns(conn, table)))
    return "\n".join(parts)


def generate_0008() -> str:
    conn = _schema(VERSIONS_0008)
    parts = [HEADER_0008]
    for table in ("products", *SYNC_TABLES_0008):
        parts.append(_triggers(table, _columns(conn, table)))
    return "\n".join(parts)


def main() -> int:
    targets = ((TARGET, generate()), (TARGET_0008, generate_0008()))
    if "--check" in sys.argv:
        stale = [t.name for t, sql in targets if not t.exists() or t.read_text(encoding="utf-8") != sql]
        if stale:
            print(f"{', '.join(stale)} : plus à jour, relancez `python -m tools.gen_sync_sql`.")
            return 1
        print("Migrations de synchronisation à jour.")
        return 0
    for target, sql in targets:
        Path(target).write_text(sql, encoding="utf-8", newline="\n")
        print(f"Écrit : {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
