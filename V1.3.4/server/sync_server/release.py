"""Politique de mise à jour des postes (lecture, évaluation, modification)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg

from sync_server.versions import VALID, is_older

STATUSES = ("OK", "UPDATE_AVAILABLE", "UPDATE_REQUIRED")


class ReleaseError(Exception):
    """Politique invalide."""


@dataclass(frozen=True)
class Release:
    status: str
    target_version: str | None
    message: str
    download_url: str


def get_release(conn: psycopg.Connection) -> Release:
    row = conn.execute(
        "SELECT status, target_version, message, download_url FROM app_release WHERE id = 1"
    ).fetchone()
    return Release(row["status"], row["target_version"], row["message"], row["download_url"])


def evaluate(release: Release, client_version: str | None) -> str:
    """Statut qui s'applique à CE poste : un poste déjà à la version visée est OK."""
    if release.status == "OK" or not is_older(client_version, release.target_version):
        return "OK"
    return release.status


def as_response(release: Release, client_version: str | None) -> dict[str, Any]:
    status = evaluate(release, client_version)
    return {
        "status": status,
        "target_version": release.target_version,
        "message": release.message if status != "OK" else "",
        "download_url": release.download_url if status != "OK" else "",
    }


def set_release(
    conn: psycopg.Connection,
    status: str,
    target_version: str | None = None,
    message: str = "",
    download_url: str = "",
    changed_by: str = "cli",
) -> Release:
    if status not in STATUSES:
        raise ReleaseError(f"Statut inconnu : {status} (attendu : {', '.join(STATUSES)}).")
    message = " ".join(message.split())
    download_url = download_url.strip()
    if status == "OK":
        target_version = None  # plus rien à imposer
    else:
        if not target_version or not VALID.match(target_version.strip()):
            raise ReleaseError("Indiquez la version visée au format 1.4.0 (--version).")
        target_version = target_version.strip()
    if len(message) > 300:
        raise ReleaseError("Le message ne doit pas dépasser 300 caractères.")
    if download_url and not download_url.lower().startswith(("https://", "http://")):
        raise ReleaseError("L'adresse de téléchargement doit commencer par https://.")

    conn.execute(
        "UPDATE app_release SET status = %s, target_version = %s, message = %s, "
        "download_url = %s, updated_at = now(), updated_by = %s WHERE id = 1",
        (status, target_version, message, download_url, changed_by),
    )
    conn.execute(
        "INSERT INTO app_release_history "
        "(status, target_version, message, download_url, changed_by) VALUES (%s, %s, %s, %s, %s)",
        (status, target_version, message, download_url, changed_by),
    )
    conn.commit()
    return get_release(conn)
