"""Écran de mise à jour obligatoire."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from app.core.update_policy import UpdatePolicy
from app.core.version import APP_VERSION
from app.ui.theme import CardPage, make_button, make_label

if TYPE_CHECKING:
    from app.ui.main_window import MainWindow

DEFAULT_MESSAGE = (
    "Une mise à jour de l'application est nécessaire (correctif de sécurité ou de fiabilité). "
    "Contactez l'équipe de développement pour l'obtenir."
)


class UpdateRequiredPage(CardPage):
    """Remplace tout le reste de l'application tant que la mise à jour n'est pas faite."""

    def __init__(self, win: MainWindow, policy: UpdatePolicy) -> None:
        super().__init__(
            "Mise à jour obligatoire",
            policy.message or DEFAULT_MESSAGE,
            width=620,
        )
        self.win = win
        win.sidebar.hide()  # plus aucune navigation possible
        self.form.addRow("Version installée", make_label(APP_VERSION))
        self.form.addRow("Version requise", make_label(policy.target_version or "—"))
        self.info = make_label(
            "Vos données sont conservées. Une fois la mise à jour installée, l'application "
            "redémarre normalement.",
            "muted",
        )
        self.body.insertWidget(self.body.indexOf(self.error), self.info)

        quit_button = make_button("Quitter", "secondary")
        quit_button.clicked.connect(lambda _checked=False: win.close())
        check = make_button("Vérifier à nouveau", "secondary")
        check.clicked.connect(lambda _checked=False: self._recheck())
        buttons = [quit_button, check]
        if policy.download_url:
            download = make_button("Télécharger la mise à jour")
            download.clicked.connect(
                lambda _checked=False: QDesktopServices.openUrl(QUrl(policy.download_url))
            )
            buttons.append(download)
        self.add_buttons(*buttons)

    def _recheck(self) -> None:
        self.set_error("")
        self.info.setText("Vérification auprès du serveur…")
        self.win.request_policy_check()
