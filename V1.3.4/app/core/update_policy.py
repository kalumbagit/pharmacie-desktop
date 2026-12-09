"""Politique de mise à jour : le serveur décide, le poste obéit.

Trois états, définis côté serveur (table `app_release`) :
- OK                : rien à signaler ;
- UPDATE_AVAILABLE  : une mise à jour existe, simple alerte ;
- UPDATE_REQUIRED   : mise à jour obligatoire (correctif de sécurité...) : l'application se bloque
                      et le serveur refuse la synchronisation tant que le poste est en retard.

Le statut s'évalue TOUJOURS avec la version réellement installée : un poste déjà mis à jour
n'est plus concerné, sans attendre que le serveur repasse à OK.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from app.core import version as _version
from app.core.version import is_older

OK = "OK"
AVAILABLE = "UPDATE_AVAILABLE"
REQUIRED = "UPDATE_REQUIRED"
STATUSES = (OK, AVAILABLE, REQUIRED)


@dataclass(frozen=True)
class UpdatePolicy:
    status: str = OK
    target_version: str | None = None
    message: str = ""
    download_url: str = ""

    def effective_status(self, current: str | None = None) -> str:
        """Statut qui s'applique à la version installée (OK si elle atteint la version visée)."""
        installed = current or _version.APP_VERSION
        if self.status not in (AVAILABLE, REQUIRED):
            return OK
        if not is_older(installed, self.target_version):
            return OK
        return self.status


def from_server(payload: dict[str, object]) -> UpdatePolicy:
    """Politique décrite par le serveur. Une valeur inconnue est ignorée (reste OK) : une
    réponse mal formée ne doit jamais bloquer les utilisateurs."""
    status = payload.get("status")
    if status not in STATUSES:
        return UpdatePolicy()
    return UpdatePolicy(
        status=str(status),
        target_version=(str(payload["target_version"]) if payload.get("target_version") else None),
        message=str(payload.get("message") or "")[:300],
        download_url=str(payload.get("download_url") or ""),
    )


def load_policy(conn: sqlite3.Connection) -> UpdatePolicy:
    try:
        row = conn.execute(
            "SELECT update_status, update_target, update_message, update_url "
            "FROM sync_state WHERE id = 1"
        ).fetchone()
    except sqlite3.OperationalError:  # base pas encore migrée
        return UpdatePolicy()
    if row is None:
        return UpdatePolicy()
    return UpdatePolicy(
        row["update_status"], row["update_target"], row["update_message"], row["update_url"]
    )


def save_policy(conn: sqlite3.Connection, policy: UpdatePolicy) -> None:
    conn.execute(
        "UPDATE sync_state SET update_status = ?, update_target = ?, update_message = ?, "
        "update_url = ?, update_checked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = 1",
        (policy.status, policy.target_version, policy.message, policy.download_url),
    )
