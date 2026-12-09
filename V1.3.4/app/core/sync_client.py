"""Moteur de synchronisation côté poste (sans interface graphique).

Un cycle = ENVOYER les changements locaux en attente, puis RECEVOIR ceux des autres postes.
Tout est conçu pour qu'une coupure à n'importe quel moment ne perde ni ne duplique rien :
- l'envoi est idempotent (le serveur ignore un `seq` déjà traité) ;
- le curseur de réception n'avance que dans la MÊME transaction que l'application des données ;
- un changement impossible à appliquer est conservé dans `sync_rejects`, jamais jeté.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.database import transaction
from app.core.errors import AppError
from app.core.version import APP_VERSION
from app.core.sync_spec import APPEND_ONLY, SYNC_TABLES, synced_columns
from app.core.sync_state import applying_remote, pending_count, status

logger = logging.getLogger(__name__)

BATCH = 500


class SyncNetworkError(AppError):
    """Serveur injoignable (hors ligne, délai dépassé...). Réessayer plus tard."""


class SyncAuthError(AppError):
    """Jeton refusé (invalide ou poste révoqué)."""


class SyncServerError(AppError):
    """Réponse d'erreur du serveur."""


class SyncUpgradeRequired(AppError):
    """Le serveur refuse ce poste : une mise à jour de l'application est obligatoire (HTTP 426)."""

    def __init__(self, message: str, target_version: str | None, download_url: str) -> None:
        super().__init__(message)
        self.target_version = target_version
        self.download_url = download_url


class Transport(Protocol):
    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]: ...


def is_local_address(host: str) -> bool:
    """Vrai pour `localhost` et les ADRESSES IP du réseau local ou de la machine
    (127.x, 10.x, 172.16-31.x, 192.168.x, ::1, fc00::/7). Un nom de domaine n'en fait jamais
    partie : il faut alors https."""
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def is_encrypted(url: str) -> bool:
    return urllib.parse.urlparse(url).scheme == "https"


def check_url(url: str) -> str:
    """Valide l'adresse du serveur. `http://` n'est accepté que pour la machine elle-même ou une
    adresse IP du réseau local (tests, clinique sans accès extérieur) ; tout serveur joignable
    par Internet doit utiliser https, pour que le jeton ne circule pas en clair."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SyncServerError("Adresse du serveur invalide (ex. : https://sync.mapharmacie.cm).")
    if parsed.scheme == "http" and not is_local_address(parsed.hostname):
        raise SyncServerError(
            "Adresse non sécurisée : utilisez https://. Le http:// n'est accepté que pour une "
            "adresse du réseau local (ex. : http://192.168.1.20:8000)."
        )
    return url.strip().rstrip("/")


def _upgrade_required(exc: urllib.error.HTTPError) -> SyncUpgradeRequired:
    try:
        detail = json.loads(exc.read().decode("utf-8")).get("detail", {})
    except (ValueError, AttributeError, OSError):
        detail = {}
    if not isinstance(detail, dict):
        detail = {}
    return SyncUpgradeRequired(
        str(detail.get("message") or "Une mise à jour de l'application est obligatoire."),
        detail.get("target_version"),
        str(detail.get("download_url") or ""),
    )


class HttpTransport:
    """Client HTTP minimal (bibliothèque standard : aucune dépendance en plus)."""

    def __init__(self, base_url: str, token: str, timeout: float = 20.0) -> None:
        self._base = check_url(base_url)
        self._token = token
        self._timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = self._base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                # Version installée : le serveur décide avec elle si ce poste doit être mis à jour.
                "X-App-Version": APP_VERSION,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self._timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 426:
                raise _upgrade_required(exc) from exc
            if exc.code == 401:
                raise SyncAuthError("Jeton refusé par le serveur (invalide ou poste révoqué).") from exc
            if exc.code in (502, 503, 504):
                raise SyncNetworkError(f"Serveur momentanément indisponible (HTTP {exc.code}).") from exc
            raise SyncServerError(f"Erreur du serveur (HTTP {exc.code}).") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise SyncNetworkError("Serveur injoignable.") from exc
        except json.JSONDecodeError as exc:
            raise SyncServerError("Réponse du serveur illisible.") from exc

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("GET", path, params=params)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, body=body)

    def app_status(self) -> dict[str, object]:
        """Politique de mise à jour applicable à CE poste (selon sa version)."""
        return self._request("GET", "/v1/app/status")

    def ping(self) -> None:
        """Test de connexion rapide (détection « en ligne / hors ligne »)."""
        self._request("GET", "/health", timeout=4.0)


# --- application d'un changement reçu ---------------------------------------------------
class ApplyError(Exception):
    """Un changement reçu ne peut pas être appliqué ici (conflit, contrainte...)."""


def _table_columns(conn: sqlite3.Connection, table: str, cache: dict[str, list[str]]) -> list[str]:
    if table not in cache:
        cache[table] = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    return cache[table]


def apply_change(
    conn: sqlite3.Connection, change: dict[str, Any], cache: dict[str, list[str]]
) -> None:
    """Applique UN changement reçu. Lève ApplyError (ou sqlite3.Error) s'il est impossible.

    - Tables en ajout seul (ventes, paiements, mouvements, audit) : insertion si la ligne
      n'existe pas, sinon rien (une ligne immuable ne se réécrit jamais).
    - Autres tables : insertion ou mise à jour des colonnes reçues. Une ligne déjà identique
      est laissée telle quelle.
    - `lots.quantite_disponible` n'est jamais reçue : elle est recalculée par les triggers à
      partir des mouvements."""
    table, row_id, op, payload = change["table"], change["row_id"], change["op"], change["payload"]
    if table not in SYNC_TABLES:
        raise ApplyError(f"Table inconnue : {table}")
    local_columns = _table_columns(conn, table, cache)
    allowed = set(synced_columns(table, local_columns))

    if op == "D":
        conn.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
        return

    unknown = set(payload) - allowed
    if unknown:
        raise ApplyError(f"Colonnes inconnues pour {table} : {', '.join(sorted(unknown))}")
    if payload.get("id") != row_id:
        raise ApplyError("L'identifiant du contenu ne correspond pas à la ligne annoncée.")

    keys = list(payload)
    existing = conn.execute(
        f"SELECT {', '.join(keys)} FROM {table} WHERE id = ?", (row_id,)
    ).fetchone()

    if existing is None:
        marks = ", ".join("?" for _ in keys)
        conn.execute(
            f"INSERT INTO {table} ({', '.join(keys)}) VALUES ({marks})",
            [payload[k] for k in keys],
        )
        return
    if table in APPEND_ONLY:
        return  # ligne immuable déjà présente
    if all(existing[k] == payload[k] for k in keys):
        return  # déjà à jour
    sets = [k for k in keys if k != "id"]
    if sets:
        conn.execute(
            f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",
            [payload[k] for k in sets] + [row_id],
        )


# --- moteur -----------------------------------------------------------------------------
@dataclass
class SyncReport:
    pushed: int = 0
    push_rejected: int = 0
    pulled: int = 0
    apply_conflicts: int = 0
    pending: int = 0


class SyncEngine:
    def __init__(self, conn: sqlite3.Connection, transport: Transport, batch: int = BATCH) -> None:
        self._conn = conn
        self._transport = transport
        self._batch = batch

    # envoi ------------------------------------------------------------------------------
    def push(self) -> tuple[int, int]:
        """Envoie le journal local en attente. Retourne (acceptés, refusés)."""
        conn = self._conn
        accepted = refused = 0
        while True:
            rows = conn.execute(
                "SELECT seq, table_name, row_id, op, payload FROM sync_outbox "
                "WHERE sent_at IS NULL ORDER BY seq LIMIT ?",
                (self._batch,),
            ).fetchall()
            if not rows:
                return accepted, refused
            body = {
                "changes": [
                    {
                        "seq": r["seq"],
                        "table": r["table_name"],
                        "row_id": r["row_id"],
                        "op": r["op"],
                        "payload": json.loads(r["payload"]),
                    }
                    for r in rows
                ]
            }
            result = self._transport.post("/v1/sync/push", body)
            by_seq = {r["seq"]: r for r in rows}
            with transaction(conn):
                for item in result.get("rejected", []):
                    r = by_seq.get(item["seq"])
                    if r is not None:
                        conn.execute(
                            "INSERT INTO sync_rejects (kind, ref_seq, table_name, row_id, op, "
                            "payload, error) VALUES ('PUSH', ?, ?, ?, ?, ?, ?)",
                            (r["seq"], r["table_name"], r["row_id"], r["op"], r["payload"], item["error"]),
                        )
                conn.execute(
                    "UPDATE sync_outbox SET sent_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                    "WHERE sent_at IS NULL AND seq <= ?",
                    (rows[-1]["seq"],),
                )
            refused += len(result.get("rejected", []))
            accepted += len(rows) - len(result.get("rejected", []))

    # réception --------------------------------------------------------------------------
    def pull(self) -> tuple[int, int]:
        """Reçoit et applique les changements des autres postes. Retourne (appliqués, conflits)."""
        conn = self._conn
        applied = conflicts = 0
        cache: dict[str, list[str]] = {}
        while True:
            cursor = status(conn).last_pulled_seq
            page = self._transport.get("/v1/sync/pull", {"after": cursor, "limit": self._batch})
            changes = page.get("changes", [])
            with transaction(conn):
                with applying_remote(conn):
                    for change in changes:
                        try:
                            with transaction(conn):  # point de sauvegarde par changement
                                apply_change(conn, change, cache)
                            applied += 1
                        except (ApplyError, sqlite3.Error) as exc:
                            conflicts += 1
                            logger.warning("Changement reçu non appliqué (%s) : %s", change.get("table"), exc)
                            conn.execute(
                                "INSERT INTO sync_rejects (kind, ref_seq, table_name, row_id, op, "
                                "payload, error) VALUES ('APPLY', ?, ?, ?, ?, ?, ?)",
                                (
                                    change["server_seq"], change["table"], change["row_id"],
                                    change["op"], json.dumps(change["payload"]), str(exc)[:300],
                                ),
                            )
                conn.execute(
                    "UPDATE sync_state SET last_pulled_seq = ? WHERE id = 1",
                    (max(page["next_cursor"], cursor),),
                )
            if not page.get("has_more"):
                return applied, conflicts

    def run_once(self) -> SyncReport:
        pushed, push_rejected = self.push()
        pulled, conflicts = self.pull()
        return SyncReport(pushed, push_rejected, pulled, conflicts, pending_count(self._conn))
