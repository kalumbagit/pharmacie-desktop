"""Cœur de la synchronisation : application idempotente des changements reçus (push) et
envoi des changements des autres postes (pull)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

# Tables du serveur qui ne sont PAS des miroirs de tables de poste.
SERVER_TABLES = frozenset(
    {"devices", "change_log", "server_migrations", "app_release", "app_release_history"}
)

# Verrou consultatif : sérialise les envois pour que l'ordre de validation (commit) des
# transactions soit celui de `server_seq`. Sans cela, un poste pourrait lire le changement
# n° 11 avant que le n° 10 soit validé, puis avancer son curseur au-delà et ne jamais
# recevoir le n° 10.
PUSH_LOCK_ID = 7_302_002

OPS = ("I", "U", "D")


class ChangeError(Exception):
    """Changement invalide (refusé, mais sans bloquer les suivants)."""


@dataclass(frozen=True)
class IncomingChange:
    seq: int
    table: str
    row_id: int
    op: str
    payload: dict[str, Any]


def load_mirror_schema(conn: psycopg.Connection) -> dict[str, set[str]]:
    """Tables miroir et leurs colonnes, lues dans le schéma réel."""
    rows = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema()"
    ).fetchall()
    schema: dict[str, set[str]] = {}
    for row in rows:
        if row["table_name"] not in SERVER_TABLES:
            schema.setdefault(row["table_name"], set()).add(row["column_name"])
    return schema


def _apply(conn: psycopg.Connection, schema: dict[str, set[str]], ch: IncomingChange) -> None:
    columns = schema.get(ch.table)
    if columns is None:
        raise ChangeError(f"Table inconnue : {ch.table}")
    table = sql.Identifier(ch.table)

    if ch.op == "D":
        conn.execute(sql.SQL("DELETE FROM {t} WHERE id = %s").format(t=table), (ch.row_id,))
        return

    payload = ch.payload
    unknown = set(payload) - columns
    if unknown:
        raise ChangeError(f"Colonnes inconnues pour {ch.table} : {', '.join(sorted(unknown))}")
    if payload.get("id") != ch.row_id:
        raise ChangeError("L'identifiant du contenu ne correspond pas à la ligne annoncée.")

    keys = list(payload)
    updates = [k for k in keys if k != "id"]
    statement = sql.SQL("INSERT INTO {t} ({cols}) VALUES ({vals}) ON CONFLICT (id) DO {action}").format(
        t=table,
        cols=sql.SQL(", ").join(sql.Identifier(k) for k in keys),
        vals=sql.SQL(", ").join(sql.Placeholder() for _ in keys),
        action=(
            sql.SQL("UPDATE SET {sets}").format(
                sets=sql.SQL(", ").join(
                    sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(k)) for k in updates
                )
            )
            if updates
            else sql.SQL("NOTHING")
        ),
    )
    conn.execute(statement, [payload[k] for k in keys])


def _describe(exc: Exception) -> str:
    if isinstance(exc, psycopg.Error):
        diag = exc.diag
        detail = diag.message_primary or str(exc)
        if diag.constraint_name:
            detail += f" [{diag.constraint_name}]"
        return detail
    return str(exc)


def push(conn: psycopg.Connection, device_id: int, changes: list[IncomingChange]) -> dict[str, Any]:
    """Applique un paquet de changements (ordre croissant de `seq`) en une transaction.

    - Idempotent : un `seq` déjà traité pour ce poste est ignoré.
    - Chaque changement s'applique dans son propre point de sauvegarde : un changement refusé
      (clé étrangère, doublon, colonne inconnue...) est enregistré en REJECTED sans empêcher
      les autres de passer."""
    applied = duplicates = 0
    rejected: list[dict[str, Any]] = []

    conn.execute("SELECT pg_advisory_xact_lock(%s)", (PUSH_LOCK_ID,))
    schema = load_mirror_schema(conn)

    for ch in changes:
        known = conn.execute(
            "SELECT 1 FROM change_log WHERE device_id = %s AND origin_seq = %s",
            (device_id, ch.seq),
        ).fetchone()
        if known:
            duplicates += 1
            continue

        error: str | None = None
        try:
            if ch.op not in OPS:
                raise ChangeError(f"Opération inconnue : {ch.op}")
            with conn.transaction():  # point de sauvegarde
                _apply(conn, schema, ch)
        except (ChangeError, psycopg.Error) as exc:
            error = _describe(exc)

        conn.execute(
            "INSERT INTO change_log (device_id, origin_seq, table_name, row_id, op, payload, "
            "status, error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                device_id, ch.seq, ch.table, ch.row_id, ch.op, Jsonb(ch.payload),
                "REJECTED" if error else "OK", error,
            ),
        )
        if error:
            rejected.append({"seq": ch.seq, "error": error})
        else:
            applied += 1

    conn.commit()
    return {
        "processed_up_to": changes[-1].seq if changes else None,
        "applied": applied,
        "duplicates": duplicates,
        "rejected": rejected,
    }


def pull(conn: psycopg.Connection, device_id: int, after: int, limit: int) -> dict[str, Any]:
    """Changements des AUTRES postes validés après le curseur `after`, dans l'ordre.

    `next_cursor` avance toujours : jusqu'au dernier changement renvoyé s'il en reste, sinon
    jusqu'à la tête du journal (ce qui saute aussi les changements du poste lui-même)."""
    head = conn.execute("SELECT COALESCE(MAX(server_seq), 0) AS head FROM change_log").fetchone()["head"]
    rows = conn.execute(
        "SELECT server_seq, table_name, row_id, op, payload FROM change_log "
        "WHERE server_seq > %s AND server_seq <= %s AND status = 'OK' AND device_id <> %s "
        "ORDER BY server_seq LIMIT %s",
        (after, head, device_id, limit + 1),
    ).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    conn.commit()
    return {
        "changes": [
            {
                "server_seq": r["server_seq"],
                "table": r["table_name"],
                "row_id": r["row_id"],
                "op": r["op"],
                "payload": r["payload"],
            }
            for r in rows
        ],
        "next_cursor": rows[-1]["server_seq"] if has_more else max(head, after),
        "has_more": has_more,
    }
