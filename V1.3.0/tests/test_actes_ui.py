"""Interface : catalogue d'actes, caisse avec actes, produits sans lot."""

from __future__ import annotations

import os
import time
from datetime import date, timedelta

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.database import connect, migrate  # noqa: E402
from app.core.security import Permission, UserContext  # noqa: E402
from app.core.sync_state import insert_row  # noqa: E402
from app.services.actes import ServiceInput  # noqa: E402
from app.services.products import ProductInput  # noqa: E402
from app.services.sales import SaleResult  # noqa: E402
from app.services.suppliers import SupplierInput  # noqa: E402
from app.ui.cash_pages import CashPage  # noqa: E402
from app.ui.lot_pages import LotReceivePage  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.product_pages import ProductFormPage  # noqa: E402
from app.ui.service_pages import ServiceFormPage, ServicesPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def window(tmp_path, monkeypatch, qapp):
    """Fenêtre principale réelle, connectée en administrateur."""
    monkeypatch.setenv("PHARMACIE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PHARMACIE_DOCUMENTS_DIR", str(tmp_path / "docs"))
    settings = Settings.load()
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    migrate(conn)
    uid = insert_row(
        conn,
        "users",
        {"identifiant": "admin", "nom": "Admin", "prenom": "A", "password_hash": "h", "role_id": 1},
    )
    win = MainWindow(settings, conn)
    win._ctx = UserContext(uid, "admin", "A Admin", "ADMIN", frozenset(p.value for p in Permission))
    yield win
    win.close()
    deadline = time.monotonic() + 3
    while win.sync_worker.is_running() and time.monotonic() < deadline:
        time.sleep(0.02)
    conn.close()
    win.deleteLater()
    qapp.processEvents()


def _stock_a_product(win, name="Paracétamol", quantity=50):
    ctx = win.ctx
    product = win.products.create_product(ctx, ProductInput(nom_commercial=name, prix_vente=1000))
    supplier = win.suppliers.create_supplier(ctx, SupplierInput(nom="Fournisseur"))
    win.lots.receive_stock(
        ctx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="L1",
        date_peremption=(date.today() + timedelta(days=300)).isoformat(),
        quantite=quantity,
    )
    return product, supplier


# --- catalogue --------------------------------------------------------------------------
def test_catalog_pages_create_edit_and_deactivate(window):
    window.show_services()
    assert isinstance(window._page, ServicesPage)
    window.show_service_form(None)
    form = window._page
    assert isinstance(form, ServiceFormPage)
    form.libelle.setText("Consultation générale")
    form.departement.setCurrentIndex(form.departement.findData("CONSULTATION"))
    form.prix.setValue(3000)
    form._submit()
    assert isinstance(window._page, ServicesPage) and window._page.table.rowCount() == 1
    assert (
        window._page.table.item(0, 2)
        .text()
        .replace("\u202f", " ")
        .replace("\xa0", " ")
        .startswith("3 000")
    )

    # Un libellé en double est refusé avec un message clair, la page reste ouverte.
    window.show_service_form(None)
    form = window._page
    form.libelle.setText("consultation GÉNÉRALE")
    form.prix.setValue(100)
    form._submit()
    assert "existe déjà" in form.error.text() and isinstance(window._page, ServiceFormPage)


# --- caisse -----------------------------------------------------------------------------
def test_cash_page_bills_products_and_acts_together(window, monkeypatch):
    product, _ = _stock_a_product(window)
    ctx = window.ctx
    consult = window.service_catalog.create_service(
        ctx, ServiceInput("Consultation", "CONSULTATION", 3000)
    )
    forfait = window.service_catalog.create_service(
        ctx, ServiceInput("Accouchement normal", "MATERNITE", 50000, prix_modifiable=True)
    )
    window.cash.open_session(ctx, 0)
    window.show_cash()
    page = window._page
    assert isinstance(page, CashPage) and not page.act_block.isHidden()

    page.act_picker.setCurrentText(next(k for k, s in page._services.items() if s.id == consult.id))
    page._add_act()
    # Acte à prix libre : le prix est demandé à la caisse.
    monkeypatch.setattr(QInputDialog, "getInt", staticmethod(lambda *a, **k: (65000, True)))
    page.act_picker.setCurrentText(next(k for k, s in page._services.items() if s.id == forfait.id))
    page._add_act()
    page.results.selectRow(0)
    page._add_selected("UNITE")

    assert len(page.acts) == 2 and len(page.cart) == 1
    assert page.cart_table.rowCount() == 3  # actes d'abord, puis produits
    assert page.cart_table.item(0, 0).text() == "Consultation"
    assert page.cart_table.item(2, 0).text() == "Paracétamol"
    assert page._quote.net == 3000 + 65000 + 1000

    # Gestes habituels du panier sur une ligne d'acte.
    page.cart_table.selectRow(0)
    page._change_qty(+1)
    assert page.acts[0].quantite == 2 and page._quote.net == 6000 + 65000 + 1000
    page._remove()
    assert [a.service.id for a in page.acts] == [forfait.id]

    shown: list[SaleResult] = []
    monkeypatch.setattr(window, "show_sale_done", shown.append)
    page.pay_amount.setValue(page._quote.net)
    page._validate()
    assert page.error.text() == ""
    [result] = shown
    assert len(result.service_lines) == 1 and len(result.lines) == 1
    assert result.sale.montant_net == 65000 + 1000 and result.sale.reste == 0


def test_cash_page_hides_the_acts_block_when_the_catalog_is_empty(window):
    _stock_a_product(window)
    window.cash.open_session(window.ctx, 0)
    window.show_cash()
    assert window._page.act_block.isHidden()


def test_cash_page_refuses_an_empty_bill(window):
    window.cash.open_session(window.ctx, 0)
    window.show_cash()
    assert not window._page.btn_validate.isEnabled()


# --- produits sans lot -------------------------------------------------------------------
def test_product_form_creates_a_product_without_lot(window):
    window.show_product_form(None)
    form = window._page
    assert isinstance(form, ProductFormPage) and form.suivi_lot.isChecked()
    form.nom.setText("Carnet de santé")
    form.prix_vente.setValue(500)
    form.suivi_lot.setChecked(False)
    form._submit()
    assert form.error.text() == ""
    product = window.products.list_products(window.ctx)[0]
    assert product.suivi_lot is False


def test_reception_page_hides_lot_fields_for_a_product_without_lot(window):
    ctx = window.ctx
    carnet = window.products.create_product(
        ctx, ProductInput(nom_commercial="Carnet", prix_vente=500, suivi_lot=False)
    )
    normal = window.products.create_product(
        ctx, ProductInput(nom_commercial="Sirop", prix_vente=900)
    )
    window.suppliers.create_supplier(ctx, SupplierInput(nom="F"))
    window.show_lot_receive()
    page = window._page
    assert isinstance(page, LotReceivePage)

    def visible(widget):
        return page.form.isRowVisible(widget)

    page.product.setCurrentIndex(page.product.findData(normal.id))
    assert visible(page.numero) and visible(page.peremption)
    page.product.setCurrentIndex(page.product.findData(carnet.id))
    assert not visible(page.numero) and not visible(page.peremption) and not visible(page.fab_date)
    assert "sans lot" in page.hint.text()

    page.supplier.setCurrentIndex(0)
    page.quantite.setValue(25)
    page._submit()
    assert page.error.text() == ""
    [lot] = window.lots.list_lots(ctx, product_id=carnet.id)
    assert lot.quantite_disponible == 25 and lot.product_suivi_lot is False
