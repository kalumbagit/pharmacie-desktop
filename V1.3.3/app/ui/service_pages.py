"""Pages du catalogue d'actes : liste et formulaire (consultations, examens, accouchements...)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from app.core.enums import DEPARTEMENT_LABELS, Departement
from app.core.errors import AppError
from app.core.utils import format_fcfa
from app.models import Service
from app.services.actes import ServiceInput
from app.ui.theme import (
    MUTED,
    CardPage,
    fill_row,
    fit_columns,
    make_button,
    make_label,
    make_spin,
    make_table,
    selected_index,
)

if TYPE_CHECKING:
    from app.ui.main_window import MainWindow

_COLUMNS = ["Acte", "Département", "Prix", "Prix libre", "Statut"]
_STATUS_FILTERS = [("Actifs", True), ("Désactivés", False), ("Tous", None)]


class ServicesPage(QWidget):
    def __init__(self, win: MainWindow) -> None:
        super().__init__()
        self.win = win
        self._services: list[Service] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(make_label("Actes", "title"))
        layout.addWidget(
            make_label(
                "Consultations, examens, accouchements, soins… facturables à la caisse, "
                "sans stock ni numéro de lot.",
                "muted",
            )
        )

        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher (acte, département)…")
        self.status_filter = QComboBox()
        for label, value in _STATUS_FILTERS:
            self.status_filter.addItem(label, value)
        self.btn_new = make_button("Nouvel acte")
        self.btn_edit = make_button("Modifier", "secondary")
        self.btn_toggle = make_button("Désactiver", "secondary")
        self.btn_new.clicked.connect(lambda _checked=False: win.show_service_form(None))
        self.btn_edit.clicked.connect(lambda _checked=False: self._edit())
        self.btn_toggle.clicked.connect(lambda _checked=False: self._toggle())
        self.search.textChanged.connect(lambda _text: self.reload())
        self.status_filter.currentIndexChanged.connect(lambda _index: self.reload())

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status_filter)
        bar.addWidget(self.btn_new)
        bar.addWidget(self.btn_edit)
        bar.addWidget(self.btn_toggle)
        layout.addLayout(bar)

        self.table = make_table(_COLUMNS)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _item: self._edit())
        layout.addWidget(self.table, 1)
        self.reload()

    def reload(self) -> None:
        index = selected_index(self.table)
        selected_id = self._services[index].id if index is not None else None
        try:
            services = self.win.service_catalog.list_services(self.win.ctx, self.search.text())
        except AppError as exc:
            QMessageBox.warning(self, "Action impossible", str(exc))
            return
        wanted = self.status_filter.currentData()
        self._services = [s for s in services if wanted is None or s.is_active == wanted]
        self.table.setRowCount(len(self._services))
        for row, s in enumerate(self._services):
            fill_row(
                self.table,
                row,
                [
                    s.libelle,
                    s.departement_label,
                    format_fcfa(s.prix),
                    "Oui" if s.prix_modifiable else "Non",
                    "Actif" if s.is_active else "Désactivé",
                ],
                foreground=None if s.is_active else MUTED,
                right=(2,),
            )
            if s.id == selected_id:
                self.table.selectRow(row)
        fit_columns(self.table, 0)
        self._update_buttons()

    def _selected(self) -> Service | None:
        index = selected_index(self.table)
        return self._services[index] if index is not None else None

    def _update_buttons(self) -> None:
        service = self._selected()
        for button in (self.btn_edit, self.btn_toggle):
            button.setEnabled(service is not None)
        inactive = service is not None and not service.is_active
        self.btn_toggle.setText("Réactiver" if inactive else "Désactiver")

    def _edit(self) -> None:
        service = self._selected()
        if service is not None:
            self.win.show_service_form(service)

    def _toggle(self) -> None:
        service = self._selected()
        if service is None:
            return
        activate = not service.is_active
        if not activate:
            answer = QMessageBox.question(
                self,
                "Désactiver l'acte",
                f"Désactiver « {service.libelle} » ?\n"
                "Il ne sera plus proposé à la caisse ; les factures déjà émises sont conservées.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            self.win.service_catalog.set_active(self.win.ctx, service.id, activate)
        except AppError as exc:
            QMessageBox.warning(self, "Action impossible", str(exc))
            return
        self.reload()


class ServiceFormPage(CardPage):
    def __init__(self, win: MainWindow, service: Service | None = None) -> None:
        super().__init__(
            "Modifier l'acte" if service else "Nouvel acte",
            "Le prix modifié ici ne change pas les factures déjà émises.",
        )
        self.win = win
        self._service = service
        self.libelle = QLineEdit(service.libelle if service else "")
        self.libelle.setPlaceholderText("Ex. : Consultation générale, Échographie, Accouchement")
        self.departement = QComboBox()
        for dep in Departement:
            self.departement.addItem(DEPARTEMENT_LABELS[dep.value], dep.value)
        if service:
            self.departement.setCurrentIndex(self.departement.findData(service.departement))
        self.prix = make_spin(100_000_000, minimum=0, suffix=" FCFA")
        self.prix.setValue(service.prix if service else 0)
        self.libre = QCheckBox("Prix modifiable à la caisse")
        self.libre.setChecked(service.prix_modifiable if service else False)
        self.libre.setToolTip(
            "Pour un forfait ou un soin de montant variable : le caissier saisit le prix au "
            "moment de la facturation (le prix ci-dessus sert de valeur proposée)."
        )
        self.form.addRow("Libellé *", self.libelle)
        self.form.addRow("Département *", self.departement)
        self.form.addRow("Prix *", self.prix)
        self.form.addRow("", self.libre)

        save = make_button("Enregistrer")
        save.clicked.connect(lambda _checked=False: self._submit())
        self.libelle.returnPressed.connect(self._submit)
        cancel = make_button("Annuler", "secondary")
        cancel.clicked.connect(lambda _checked=False: win.show_services())
        self.add_buttons(cancel, save)
        self.libelle.setFocus()

    def _submit(self) -> None:
        data = ServiceInput(
            libelle=self.libelle.text(),
            departement=self.departement.currentData(),
            prix=self.prix.value(),
            prix_modifiable=self.libre.isChecked(),
        )
        try:
            if self._service is None:
                self.win.service_catalog.create_service(self.win.ctx, data)
            else:
                self.win.service_catalog.update_service(self.win.ctx, self._service.id, data)
        except AppError as exc:
            self.set_error(str(exc))
            return
        self.win.show_services()
