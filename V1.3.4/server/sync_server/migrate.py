"""Création / mise à jour du schéma du serveur (fichiers sql/*.sql appliqués une seule fois)."""

from __future__ import annotations

from pathlib import Path

import psycopg

SQL_DIR = Path(__file__).parent / "sql"
_LOCK_ID = 7_302_001  # verrou consultatif : un seul init à la fois


def init_db(conn: psycopg.Connection) -> list[str]:
    """Applique les fichiers SQL pas encore appliqués, dans l'ordre. Retourne leurs noms."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_ID,))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS server_migrations ("
        "name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    done = {row["name"] for row in conn.execute("SELECT name FROM server_migrations")}
    applied: list[str] = []
    for path in sorted(SQL_DIR.glob("*.sql")):
        if path.name in done:
            continue
        conn.execute(path.read_text(encoding="utf-8"))  # type: ignore[arg-type]
        conn.execute("INSERT INTO server_migrations (name) VALUES (%s)", (path.name,))
        applied.append(path.name)
    conn.commit()
    return applied
