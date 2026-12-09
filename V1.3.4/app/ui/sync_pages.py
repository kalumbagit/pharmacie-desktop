"""Pages de synchronisation : rattachement à un serveur, état, conflits."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication, QHeaderView, QLineEdit, QTableWidget, QTableWidgetItem

from app.core.errors import AppError
from app.core.sync_client import HttpTransport, check_url, is_encrypted
from app.core.sync_state import (
    configure_server,
    enroll_device,
    list_rejects,
    requeue_push_rejects,
    resolve_reject,
    status,
)
from app.ui.sync_worker import (
    AUTH,
    CONFLICTS,
    DISABLED,
    ERROR,
    OFFLINE,
    PENDING,
    SYNCED,
    SYNCING,
    UPGRADE,
)
from app.ui.theme import CardPage, make_button, make_label

if TYPE_CHECKING:
    from app.ui.main_window import MainWindow

STATE_TEXT = {
    DISABLED: "Synchronisation non activée",
    SYNCING: "Synchronisation en cours…",
    SYNCED: "Synchronisé",
    PENDING: "Envoi en cours",
    OFFLINE: "Hors ligne",
    CONFLICTS: "À examiner",
    AUTH: "Jeton refusé",
    ERROR: "Erreur de synchronisation",
    UPGRADE: "Mise à jour obligatoire",
}


def describe(state: str, pending: int) -> str:
    """Texte court affiché dans la barre latérale."""
    text = STATE_TEXT.get(state, state)
    if state in (OFFLINE, PENDING, CONFLICTS) and pending:
        text += f" ({pending} en attente)"
    return text


class SyncConnectPage(CardPage):
    """Rattache ce poste à un serveur : adresse + jeton fournis par l'administrateur.

    Utilisable AVANT toute connexion (premier démarrage d'un poste admin) : aucune permission
    n'est requise ici, le jeton du serveur fait foi."""

    def __init__(self, win: MainWindow, first_run: bool = False) -> None:
        super().__init__(
            "Rattacher ce poste à un serveur",
            "Saisissez l'adresse du serveur et le jeton de ce poste (fournis par l'administrateur).",
            width=560,
        )
        self.win = win
        self._first_run = first_run
        self._waiting = False
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://sync.mapharmacie.cm")
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.form.addRow("Adresse du serveur", self.url)
        self.form.addRow("Jeton du poste", self.token)
        self.info = make_label("", "muted")
        self.body.insertWidget(self.body.indexOf(self.error), self.info)

        self.connect_button = make_button("Connecter")
        self.connect_button.clicked.connect(lambda _checked=False: self._submit())
        cancel = make_button("Retour", "secondary")
        cancel.clicked.connect(lambda _checked=False: self._back())
        self.add_buttons(cancel, self.connect_button)
        self.url.setFocus()

    def _back(self) -> None:
        if self._first_run:
            self.win.start()
        else:
            self.win.show_sync()

    def _submit(self) -> None:
        self.set_error("")
        try:
            url = check_url(self.url.text())
            token = self.token.text().strip()
            if not token:
                raise AppError("Le jeton est obligatoire.")
            # Cet appel se fait dans l'interface : délai court pour ne jamais la figer longtemps.
            self.info.setText("Connexion au serveur…")
            QApplication.processEvents()
            me = HttpTransport(url, token, timeout=6).get("/v1/whoami")  # adresse + jeton + réseau
            if not status(self.win.conn).enabled:
                enroll_device(self.win.conn, me["code"], me["role"])
            configure_server(self.win.conn, url, token)
        except AppError as exc:
            self.set_error(str(exc))
            return

        self.connect_button.setEnabled(False)
        clear = (
            ""
            if is_encrypted(url)
            else " Connexion NON chiffrée (réseau local) : à réserver aux tests."
        )
        self.info.setText(
            f"Poste « {me['code']} » ({me['role']}) reconnu.{clear} Première synchronisation en cours…"
        )
        self._waiting = True
        self.win.sync_cycle_done.connect(self._cycle_done)
        self.win.request_sync()

    def _cycle_done(self, ok: bool, message: str) -> None:
        if not self._waiting:
            return
        self._waiting = False
        self.win.sync_cycle_done.disconnect(self._cycle_done)
        if ok:
            if self._first_run:
                self.win.start()  # les utilisateurs reçus permettent de se connecter
            else:
                self.win.show_sync()
        else:
            self.connect_button.setEnabled(True)
            self.set_error(
                f"{message} Le poste est enregistré : la synchronisation reprendra seule."
            )


class SyncPage(CardPage):
    """État de la synchronisation et changements à examiner."""

    def __init__(self, win: MainWindow) -> None:
        super().__init__(
            "Synchronisation",
            "Ce poste travaille toujours en local ; les changements sont échangés avec le serveur.",
            width=860,
        )
        self.win = win
        st = status(win.conn)
        if not st.enabled:
            self.body.insertWidget(
                self.body.indexOf(self.error),
                make_label("Ce poste n'est pas rattaché à un serveur de synchronisation.", "muted"),
            )
            connect_button = make_button("Rattacher à un serveur")
            connect_button.clicked.connect(lambda _checked=False: win.show_sync_connect())
            self.add_buttons(connect_button)
            return

        self.form.addRow("Poste", make_label(f"{st.device_code} ({st.role})"))
        url = st.server_url or "—"
        if st.server_url and not is_encrypted(st.server_url):
            url += "  (non chiffré : réseau local)"
        self.form.addRow("Serveur", make_label(url))
        state, pending, detail = win.sync_state
        self.state_label = make_label(describe(state, pending))
        self.form.addRow("État", self.state_label)
        self.form.addRow("En attente d'envoi", make_label(str(st.pending)))
        self.form.addRow("Dernière synchronisation", make_label(st.last_sync_at or "jamais"))
        if st.last_error:
            self.form.addRow("Dernière erreur", make_label(st.last_error, "error"))

        rejects = list_rejects(win.conn)
        if rejects:
            self.body.insertWidget(
                self.body.indexOf(self.error),
                make_label(
                    f"{len(rejects)} changement(s) n'ont pas pu être pris en compte. Le contenu est "
                    "conservé ; marquez-les comme examinés une fois traités.",
                    "muted",
                ),
            )
            self.table = QTableWidget(len(rejects), 5)
            self.table.setHorizontalHeaderLabels(["Sens", "Table", "Ligne", "Raison", "Date"])
            self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            self.table.verticalHeader().setVisible(False)
            self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            self.table.setMinimumHeight(180)
            self._reject_ids: list[int] = []
            for row, r in enumerate(rejects):
                self._reject_ids.append(r["id"])
                sens = "Envoi refusé" if r["kind"] == "PUSH" else "Reçu, non appliqué"
                for col, value in enumerate(
                    (sens, r["table_name"], str(r["row_id"]), r["error"], r["created_at"][:19])
                ):
                    self.table.setItem(row, col, QTableWidgetItem(value))
            self.body.insertWidget(self.body.indexOf(self.error), self.table)
            done = make_button("Marquer comme examiné", "secondary")
            done.clicked.connect(lambda _checked=False: self._resolve_selected())
            self.add_buttons(done)
            if any(r["kind"] == "PUSH" for r in rejects):
                resend = make_button("Renvoyer les refusés", "secondary")
                resend.setToolTip(
                    "Remet en file d'envoi les changements refusés par le serveur, une fois "
                    "la cause corrigée."
                )
                resend.clicked.connect(lambda _checked=False: self._resend())
                self.add_buttons(resend)

        now = make_button("Synchroniser maintenant")
        now.clicked.connect(lambda _checked=False: self._sync_now())
        self.add_buttons(now)

    def _sync_now(self) -> None:
        self.win.request_sync()
        self.state_label.setText(STATE_TEXT[SYNCING])

    def _resend(self) -> None:
        requeue_push_rejects(self.win.conn)
        self.win.request_sync()
        self.win.show_sync()

    def _resolve_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            self.set_error("Sélectionnez une ligne.")
            return
        resolve_reject(self.win.conn, self._reject_ids[row])
        self.win.show_sync()
