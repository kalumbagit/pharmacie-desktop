"""Outils de synchronisation côté poste local : identité du poste, plage d'identifiants,
envoi initial des données existantes, indicateurs d'état.

Le journal `sync_outbox` est alimenté par les triggers de la migration 0005. Ce module ne
parle PAS au réseau : l'envoi vers le serveur viendra à l'étape suivante.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from app.core.database import transaction
from app.core.errors import AppError
from app.core.sync_spec import (
    ID_OFFSETS,
    ID_RANGE_SIZE,
    ROLE_ADMIN,
    ROLE_CLINIQUE,
    SNAPSHOT_ORDER,
    synced_columns,
)


class SyncError(AppError):
    """Erreur de configuration de la synchronisation."""


@dataclass(frozen=True)
class SyncStatus:
    enabled: bool
    device_code: str | None
    role: str | None
    id_offset: int
    last_pulled_seq: int
    pending: int  # changements en attente d'envoi
    server_url: str | None = None
    last_sync_at: str | None = None
    last_error: str | None = None
    open_rejects: int = 0  # changements refusés / non appliqués, à examiner


def status(conn: sqlite3.Connection) -> SyncStatus:
    row = conn.execute("SELECT * FROM sync_state WHERE id = 1").fetchone()
    return SyncStatus(
        enabled=bool(row["enabled"]),
        device_code=row["device_code"],
        role=row["role"],
        id_offset=int(row["id_offset"]),
        last_pulled_seq=int(row["last_pulled_seq"]),
        pending=pending_count(conn),
        server_url=row["server_url"],
        last_sync_at=row["last_sync_at"],
        last_error=row["last_error"],
        open_rejects=open_reject_count(conn),
    )


def open_reject_count(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM sync_rejects WHERE resolved_at IS NULL").fetchone()[0]
    )


def pending_count(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM sync_outbox WHERE sent_at IS NULL").fetchone()[0]
    )


@contextmanager
def applying_remote(conn: sqlite3.Connection) -> Generator[None]:
    """À utiliser quand le poste applique des données REÇUES du serveur : les triggers de
    capture sont suspendus, pour ne pas renvoyer au serveur ce qu'il vient de nous donner."""
    conn.execute("UPDATE sync_state SET applying = 1 WHERE id = 1")
    try:
        yield
    finally:
        conn.execute("UPDATE sync_state SET applying = 0 WHERE id = 1")


def _autoincrement_tables(conn: sqlite3.Connection) -> list[str]:
    return [
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' AND UPPER(sql) LIKE '%AUTOINCREMENT%'"
        )
    ]


def _apply_id_offset(conn: sqlite3.Connection, offset: int) -> None:
    """Les prochains identifiants de chaque table démarrent après `offset` (sans jamais
    reculer). Les lignes existantes ne changent pas."""
    if offset <= 0:
        return
    for table in _autoincrement_tables(conn):
        updated = conn.execute(
            "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (offset, table)
        ).rowcount
        if not updated:
            conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, offset))


def queue_full_snapshot(conn: sqlite3.Connection) -> int:
    """Place dans le journal TOUTES les lignes existantes des tables synchronisées, dans
    l'ordre des dépendances. À faire une fois, à l'activation. Retourne le nombre de lignes.

    L'application côté serveur est idempotente : renvoyer une ligne déjà connue est sans
    effet."""
    total = 0
    existing = {
        r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table in SNAPSHOT_ORDER:
        if table not in existing:  # base pas encore migrée jusqu'aux dernières tables
            continue
        columns = synced_columns(
            table, [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
        )
        pairs = ", ".join(f"'{c}', {c}" for c in columns)
        total += conn.execute(
            "INSERT INTO sync_outbox (table_name, row_id, op, payload) "
            f"SELECT '{table}', id, 'I', json_object({pairs}) FROM {table} ORDER BY id"
        ).rowcount
    return total


def enroll_device(
    conn: sqlite3.Connection,
    device_code: str,
    role: str,
    id_offset: int | None = None,
    queue_existing: bool | None = None,
) -> int:
    """Active la synchronisation sur ce poste.

    - `role` : 'CLINIQUE' (poste de vente) ou 'ADMIN'.
    - `id_offset` : par défaut 0 pour la clinique (ids actuels conservés) et 1 000 000 000
      pour l'admin (plage distincte).
    - `queue_existing` : envoyer les données déjà présentes. Par défaut, seulement si le poste
      contient de VRAIES données (au moins un utilisateur). Une base neuve ne contient que les
      données de départ des migrations, identiques sur tous les postes : les renvoyer pourrait
      écraser sur le serveur des modifications faites depuis.
    Retourne le nombre de lignes existantes mises en file d'envoi."""
    code = " ".join(device_code.split())
    if not code or len(code) > 40:
        raise SyncError("Le code du poste est obligatoire (40 caractères max).")
    if role not in (ROLE_CLINIQUE, ROLE_ADMIN):
        raise SyncError("Rôle de poste invalide.")
    offset = ID_OFFSETS[role] if id_offset is None else id_offset
    if offset < 0:
        raise SyncError("La plage d'identifiants ne peut pas être négative.")

    with transaction(conn):
        if conn.execute("SELECT enabled FROM sync_state WHERE id = 1").fetchone()["enabled"]:
            raise SyncError("La synchronisation est déjà activée sur ce poste.")
        _apply_id_offset(conn, offset)
        # Le journal est vide tant que `enabled = 0` : l'envoi initial le remplit en une fois.
        has_real_data = conn.execute("SELECT EXISTS (SELECT 1 FROM users)").fetchone()[0] == 1
        send_existing = has_real_data if queue_existing is None else queue_existing
        queued = queue_full_snapshot(conn) if send_existing else 0
        conn.execute(
            "UPDATE sync_state SET enabled = 1, device_code = ?, role = ?, id_offset = ?, "
            "enrolled_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1",
            (code, role, offset),
        )
    return queued


# --- configuration du serveur et résultats ----------------------------------------------
def configure_server(conn: sqlite3.Connection, url: str, token: str) -> None:
    """Enregistre l'adresse du serveur et le jeton de ce poste."""
    conn.execute(
        "UPDATE sync_state SET server_url = ?, auth_token = ? WHERE id = 1",
        (url.strip().rstrip("/"), token.strip()),
    )


def server_config(conn: sqlite3.Connection) -> tuple[str, str] | None:
    row = conn.execute("SELECT server_url, auth_token FROM sync_state WHERE id = 1").fetchone()
    if not row["server_url"] or not row["auth_token"]:
        return None
    return row["server_url"], row["auth_token"]


def record_result(conn: sqlite3.Connection, error: str | None) -> None:
    """Mémorise l'issue du dernier cycle (succès : date ; échec : message)."""
    if error is None:
        conn.execute(
            "UPDATE sync_state SET last_error = NULL, "
            "last_sync_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1"
        )
    else:
        conn.execute("UPDATE sync_state SET last_error = ? WHERE id = 1", (error[:300],))


def list_rejects(conn: sqlite3.Connection, include_resolved: bool = False) -> list[sqlite3.Row]:
    where = "" if include_resolved else "WHERE resolved_at IS NULL"
    return conn.execute(f"SELECT * FROM sync_rejects {where} ORDER BY id DESC").fetchall()


def resolve_reject(conn: sqlite3.Connection, reject_id: int) -> None:
    """Marque un refus comme examiné (il n'est pas rejoué)."""
    conn.execute(
        "UPDATE sync_rejects SET resolved_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
        "WHERE id = ? AND resolved_at IS NULL",
        (reject_id,),
    )


# --- attribution des identifiants -------------------------------------------------------
def allocate_id(conn: sqlite3.Connection, table: str) -> int | None:
    """Prochain identifiant DANS LA PLAGE DE CE POSTE, ou None si la synchronisation n'est pas
    activée (SQLite attribue alors l'identifiant lui-même, comme avant).

    Pourquoi ne pas laisser AUTOINCREMENT faire ? SQLite choisit « plus grand identifiant
    présent dans la table + 1 ». Dès qu'un poste reçoit une ligne de l'autre poste (identifiant
    dans l'AUTRE plage), ses propres nouveaux identifiants sauteraient dans cette plage et les
    deux postes finiraient par produire les mêmes. L'attribution explicite l'évite."""
    try:
        row = conn.execute("SELECT enabled, id_offset FROM sync_state WHERE id = 1").fetchone()
    except sqlite3.OperationalError:  # base pas encore migrée (outils, anciennes bases)
        return None
    if row is None or not row["enabled"]:
        return None
    low = int(row["id_offset"])
    high = low + ID_RANGE_SIZE
    current = conn.execute(
        f"SELECT MAX(id) FROM {table} WHERE id >= ? AND id < ?", (low, high)
    ).fetchone()[0]
    new_id = (current if current is not None else low) + 1
    if new_id >= high:
        raise SyncError("La plage d'identifiants de ce poste est épuisée.")
    return new_id


def insert_row(conn: sqlite3.Connection, table: str, values: dict[str, object]) -> int:
    """INSERT d'une ligne avec attribution d'identifiant adaptée à la synchronisation.
    Retourne l'identifiant de la ligne créée. `table` est toujours une constante du code."""
    new_id = allocate_id(conn, table)
    data = values if new_id is None else {"id": new_id, **values}
    columns = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    cursor = conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(data.values())
    )
    return int(cursor.lastrowid or 0)


def requeue_push_rejects(conn: sqlite3.Connection) -> int:
    """Remet dans la file d'envoi les changements REFUSÉS par le serveur (sens PUSH) qui n'ont
    pas encore été examinés, dans leur ordre d'origine. Utile quand la cause du refus a disparu
    (donnée de référence ajoutée sur le serveur, doublon corrigé...). Les refus rejoués sont
    marqués comme examinés ; s'ils sont refusés à nouveau, de nouveaux refus apparaissent.
    Retourne le nombre de changements remis en file."""
    with transaction(conn):
        rows = conn.execute(
            "SELECT id, table_name, row_id, op, payload FROM sync_rejects "
            "WHERE kind = 'PUSH' AND resolved_at IS NULL ORDER BY ref_seq, id"
        ).fetchall()
        for r in rows:
            conn.execute(
                "INSERT INTO sync_outbox (table_name, row_id, op, payload) VALUES (?, ?, ?, ?)",
                (r["table_name"], r["row_id"], r["op"], r["payload"]),
            )
            conn.execute(
                "UPDATE sync_rejects SET resolved_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "WHERE id = ?",
                (r["id"],),
            )
    return len(rows)
