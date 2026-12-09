"""Synchronisation en arrière-plan : un thread dédié, avec SA propre connexion SQLite.

L'interface ne bloque jamais sur le réseau. Le thread s'exécute toutes les `interval` secondes
(ou tout de suite sur demande) : il teste la connexion, envoie le journal local, reçoit les
changements des autres postes, puis signale l'état à l'interface.

C'est un thread Python « daemon » et non un QThread : si le serveur se fige en pleine
synchronisation et que l'utilisateur ferme l'application, le thread n'empêche ni ne fait
planter la fermeture (un QThread encore actif à la destruction provoque un abort). Une
transaction SQLite interrompue est simplement annulée ; rien n'est perdu (voir sync_client).
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from app.core.database import connect
from app.core.sync_client import (
    HttpTransport,
    SyncAuthError,
    SyncEngine,
    SyncNetworkError,
    SyncServerError,
    SyncUpgradeRequired,
)
from app.core.update_policy import REQUIRED, UpdatePolicy, from_server, save_policy
from app.core.sync_state import pending_count, record_result, server_config, status

logger = logging.getLogger(__name__)

# États signalés à l'interface
DISABLED = "disabled"  # synchronisation non activée sur ce poste
SYNCING = "syncing"  # cycle en cours
SYNCED = "synced"  # à jour, rien en attente
PENDING = "pending"  # connecté, mais des changements restent à envoyer
OFFLINE = "offline"  # serveur injoignable : le travail continue en local
CONFLICTS = "conflicts"  # à jour, mais des changements refusés sont à examiner
AUTH = "auth"  # jeton refusé
ERROR = "error"  # autre erreur
UPGRADE = "upgrade"  # mise à jour obligatoire : le serveur refuse la synchronisation

POLICY_CHECK_EVERY = 300.0  # secondes entre deux demandes de politique de mise à jour


class SyncWorker(QObject):
    status_changed = Signal(str, int, str)  # état, changements en attente, détail
    cycle_done = Signal(bool, str)  # succès ?, message
    data_received = Signal()
    # statut, version visée, message, adresse de téléchargement
    update_policy_changed = Signal(str, str, str, str)  # des données d'un autre poste ont été appliquées

    def __init__(self, db_path: Path | str, interval: float = 15.0) -> None:
        super().__init__()
        self._db_path = db_path
        self._interval = interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_policy_check = float("-inf")
        self._force_policy_check = False

    # --- thread -----------------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="pharmacie-sync", daemon=True)
        self._thread.start()

    def run(self) -> None:
        conn = connect(self._db_path)
        try:
            while not self._stop.is_set():
                self.run_cycle(conn)
                self._wake.wait(self._interval)
                self._wake.clear()
        finally:
            conn.close()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def check_policy_now(self) -> None:
        """Redemande la politique de mise à jour au prochain cycle (bouton « Vérifier »)."""
        self._force_policy_check = True
        self._wake.set()

    def sync_now(self) -> None:
        """Demande un cycle immédiat (sans attendre l'intervalle)."""
        self._wake.set()

    def stop(self, wait: float = 1.0) -> None:
        """Demande l'arrêt et attend AU PLUS `wait` secondes : un appel réseau en cours n'est
        jamais attendu (le thread daemon s'éteint avec le processus)."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(wait)

    def _refresh_policy(self, conn, transport: HttpTransport) -> None:
        """Interroge le serveur sur la politique de mise à jour (au plus toutes les 5 minutes)."""
        now = time.monotonic()
        if not self._force_policy_check and now - self._last_policy_check < POLICY_CHECK_EVERY:
            return
        self._force_policy_check = False
        self._last_policy_check = now
        try:
            policy = from_server(transport.app_status())
        except SyncServerError as exc:
            # Serveur pas encore à jour (route absente...) : la synchronisation ne doit pas en
            # souffrir. On garde la dernière consigne connue.
            logger.warning("Politique de mise à jour indisponible : %s", exc)
            return
        self._publish_policy(conn, policy)

    def _publish_policy(self, conn, policy: UpdatePolicy) -> None:
        save_policy(conn, policy)  # mémorisée : un poste hors ligne reste soumis à la consigne
        if not self._stop.is_set():
            self.update_policy_changed.emit(
                policy.status,
                policy.target_version or "",
                policy.message,
                policy.download_url,
            )

    def _emit(self, state: str, pending: int, detail: str) -> None:
        if not self._stop.is_set():  # jamais d'émission pendant / après la fermeture
            self.status_changed.emit(state, pending, detail)

    def _done(self, ok: bool, message: str) -> None:
        if not self._stop.is_set():
            self.cycle_done.emit(ok, message)

    # --- un cycle (testable sans thread) ----------------------------------------------
    def run_cycle(self, conn) -> None:
        state = status(conn)
        if not state.enabled:
            self._emit(DISABLED, 0, "")
            return
        config = server_config(conn)
        if config is None:
            self._emit(ERROR, state.pending, "Serveur non configuré.")
            return

        self._emit(SYNCING, state.pending, "")
        try:
            transport = HttpTransport(*config)
            transport.ping()
            self._refresh_policy(conn, transport)
            report = SyncEngine(conn, transport).run_once()
        except SyncUpgradeRequired as exc:
            # Le serveur a refusé ce poste : on retient la consigne, même hors ligne ensuite.
            self._publish_policy(
                conn,
                UpdatePolicy(
                    REQUIRED, exc.target_version, str(exc)[:300], exc.download_url
                ),
            )
            self._emit(UPGRADE, pending_count(conn), str(exc))
            self._done(False, str(exc))
            return
        except SyncNetworkError as exc:
            self._emit(OFFLINE, pending_count(conn), str(exc))
            self._done(False, str(exc))
            return
        except SyncAuthError as exc:
            record_result(conn, str(exc))
            self._emit(AUTH, pending_count(conn), str(exc))
            self._done(False, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 : le thread ne doit jamais s'arrêter
            logger.exception("Échec de la synchronisation")
            record_result(conn, str(exc))
            self._emit(ERROR, pending_count(conn), str(exc))
            self._done(False, str(exc))
            return

        record_result(conn, None)
        after = status(conn)
        if report.pulled:
            self.data_received.emit()
        if after.open_rejects:
            state_name = CONFLICTS
        elif report.pending:
            state_name = PENDING
        else:
            state_name = SYNCED
        self._emit(state_name, report.pending, "")
        self._done(True, "")
