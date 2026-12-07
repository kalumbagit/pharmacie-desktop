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
    ROLE_ADMIN,
    ROLE_CLINIQUE,
    SYNC_TABLES,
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


def status(conn: sqlite3.Connection) -> SyncStatus:
    row = conn.execute("SELECT * FROM sync_state WHERE id = 1").fetchone()
    return SyncStatus(
        enabled=bool(row["enabled"]),
        device_code=row["device_code"],
        role=row["role"],
        id_offset=int(row["id_offset"]),
        last_pulled_seq=int(row["last_pulled_seq"]),
        pending=pending_count(conn),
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
    for table in SYNC_TABLES:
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
) -> int:
    """Active la synchronisation sur ce poste.

    - `role` : 'CLINIQUE' (poste de vente) ou 'ADMIN'.
    - `id_offset` : par défaut 0 pour la clinique (ids actuels conservés) et 1 000 000 000
      pour l'admin (plage distincte).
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
        queued = queue_full_snapshot(conn)
        conn.execute(
            "UPDATE sync_state SET enabled = 1, device_code = ?, role = ?, id_offset = ?, "
            "enrolled_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1",
            (code, role, offset),
        )
    return queued
