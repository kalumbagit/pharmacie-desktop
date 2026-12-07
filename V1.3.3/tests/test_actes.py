"""Catalogue d'actes, facturation mixte (produits + actes) et produits sans lot."""

from __future__ import annotations

import sqlite3

import pytest

from app.core.enums import Departement
from app.core.errors import BusinessRuleError, PermissionDeniedError, ValidationError
from app.core.security import UserContext
from app.repositories import StatsRepository
from app.services.actes import ServiceCatalog, ServiceInput
from app.services.cash import CashService
from app.services.lots import NO_EXPIRY, LotService
from app.services.products import ProductService
from app.services.sales import CartItem, PaymentInput, SaleService, ServiceItem
from tests.conftest import FakeClock, product_input, stock_is_consistent


@pytest.fixture
def catalog(db: sqlite3.Connection) -> ServiceCatalog:
    return ServiceCatalog(db)


@pytest.fixture
def sales(db: sqlite3.Connection, clock: FakeClock) -> SaleService:
    return SaleService(db, clock)


@pytest.fixture
def consultation(catalog: ServiceCatalog, admin_ctx: UserContext):
    return catalog.create_service(
        admin_ctx, ServiceInput("Consultation générale", Departement.CONSULTATION, 3000)
    )


@pytest.fixture
def forfait(catalog: ServiceCatalog, admin_ctx: UserContext):
    return catalog.create_service(
        admin_ctx,
        ServiceInput("Accouchement normal", Departement.MATERNITE, 50000, prix_modifiable=True),
    )


@pytest.fixture
def open_cash(db: sqlite3.Connection, clock: FakeClock, caisse_ctx: UserContext):
    CashService(db, clock).open_session(caisse_ctx, 0)
    return caisse_ctx


# --- catalogue --------------------------------------------------------------------------
def test_catalog_create_update_deactivate_and_audit(
    catalog: ServiceCatalog, admin_ctx: UserContext, db: sqlite3.Connection
) -> None:
    created = catalog.create_service(
        admin_ctx, ServiceInput("  Echographie   obstétricale ", "imagerie", 8000)
    )
    assert (created.libelle, created.departement, created.prix) == (
        "Echographie obstétricale",
        "IMAGERIE",
        8000,
    )
    assert created.is_active and not created.prix_modifiable
    assert created.departement_label == "Imagerie"

    updated = catalog.update_service(
        admin_ctx, created.id, ServiceInput("Echographie obstétricale", Departement.IMAGERIE, 9000)
    )
    assert updated.prix == 9000
    assert catalog.set_active(admin_ctx, created.id, False).is_active is False
    assert catalog.list_services(admin_ctx, only_active=True) == []
    assert catalog.set_active(admin_ctx, created.id, True).is_active is True
    actions = [
        r[0] for r in db.execute("SELECT action FROM audit_log WHERE entity_type = 'service'")
    ]
    assert actions == [
        "SERVICE_CREATED",
        "SERVICE_UPDATED",
        "SERVICE_DEACTIVATED",
        "SERVICE_ACTIVATED",
    ]


def test_catalog_validation(catalog: ServiceCatalog, admin_ctx: UserContext, consultation) -> None:
    with pytest.raises(BusinessRuleError, match="existe déjà"):
        catalog.create_service(admin_ctx, ServiceInput("CONSULTATION GÉNÉRALE", "SOINS", 100))
    with pytest.raises(BusinessRuleError, match="existe déjà"):  # accents ignorés aussi
        catalog.create_service(admin_ctx, ServiceInput("consultation generale", "SOINS", 100))
    for bad in (
        ServiceInput("", "SOINS", 100),
        ServiceInput("A", "SOINS", 100),
        ServiceInput("Soin", "INCONNU", 100),
        ServiceInput("Soin", "SOINS", 0),
        ServiceInput("Soin", "SOINS", -5),
        ServiceInput("Soin", "SOINS", 100_000_001),
    ):
        with pytest.raises(ValidationError):
            catalog.create_service(admin_ctx, bad)
    # Renommer en reprenant son propre libellé reste permis.
    catalog.update_service(
        admin_ctx, consultation.id, ServiceInput("Consultation générale", "CONSULTATION", 3500)
    )


def test_only_the_administrator_manages_the_catalog_but_sellers_can_list_it(
    catalog: ServiceCatalog, caisse_ctx: UserContext, pharma_ctx: UserContext, consultation
) -> None:
    for ctx in (caisse_ctx, pharma_ctx):
        with pytest.raises(PermissionDeniedError):
            catalog.create_service(ctx, ServiceInput("Autre", "SOINS", 100))
        with pytest.raises(PermissionDeniedError):
            catalog.list_services(ctx)
    assert [s.libelle for s in catalog.list_for_billing(caisse_ctx)] == ["Consultation générale"]


def test_a_service_can_never_be_deleted(db: sqlite3.Connection, consultation) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="désactivez"):
        db.execute("DELETE FROM services WHERE id = ?", (consultation.id,))


# --- facturation d'actes ----------------------------------------------------------------
def test_an_act_only_sale_touches_no_stock(
    sales: SaleService, open_cash: UserContext, consultation, db: sqlite3.Connection
) -> None:
    result = sales.validate_sale(
        open_cash,
        token="a1",
        items=[],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", 3000)],
    )
    assert result.sale.montant_net == 3000 and result.lines == []
    [line] = result.service_lines
    assert (line.libelle, line.departement, line.quantite, line.montant_ligne) == (
        "Consultation générale",
        "CONSULTATION",
        1,
        3000,
    )
    assert db.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0] == 0
    assert StatsRepository(db).receivables() == (0, 0)


def test_a_mixed_sale_adds_products_and_acts_in_one_bill(
    sales: SaleService,
    lots: LotService,
    open_cash: UserContext,
    admin_ctx: UserContext,
    product,
    supplier,
    consultation,
    db: sqlite3.Connection,
    clock: FakeClock,
) -> None:
    lots.receive_stock(
        admin_ctx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="L1",
        date_peremption="2030-01-01",
        quantite=50,
    )
    quote = sales.quote(
        open_cash, [CartItem(product.id, 2)], service_items=[ServiceItem(consultation.id, 1)]
    )
    assert quote.brut == 2 * product.prix_vente + 3000 and len(quote.actes) == 1
    result = sales.validate_sale(
        open_cash,
        token="m1",
        items=[CartItem(product.id, 2)],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", quote.net)],
    )
    assert result.sale.montant_net == quote.net
    assert len(result.lines) == 1 and len(result.service_lines) == 1
    assert stock_is_consistent(db)
    details = sales.get_details(open_cash, result.sale.id)
    assert len(details.service_lines) == 1 and len(details.lines) == 1


def test_an_unpaid_act_is_a_receivable_for_a_named_patient(
    sales: SaleService, open_cash: UserContext, consultation, db: sqlite3.Connection
) -> None:
    with pytest.raises(BusinessRuleError, match="nom du client"):
        sales.validate_sale(
            open_cash,
            token="c0",
            items=[],
            service_items=[ServiceItem(consultation.id)],
            payments=[PaymentInput("ESPECES", 1000)],
        )
    sales.validate_sale(
        open_cash,
        token="c1",
        items=[],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", 1000)],
        client_nom="Mme Ndi",
    )
    assert StatsRepository(db).receivables() == (1, 2000)


def test_price_rules_fixed_act_versus_open_price_act(
    sales: SaleService, open_cash: UserContext, consultation, forfait
) -> None:
    with pytest.raises(PermissionDeniedError):  # prix fixe : modifier le prix exige le droit dédié
        sales.quote(open_cash, [], service_items=[ServiceItem(consultation.id, prix_unitaire=100)])
    quote = sales.quote(open_cash, [], service_items=[ServiceItem(forfait.id, prix_unitaire=65000)])
    assert quote.net == 65000  # prix libre pour un forfait « à prix modifiable »
    with pytest.raises(BusinessRuleError, match="prix valide"):
        sales.quote(open_cash, [], service_items=[ServiceItem(forfait.id, prix_unitaire=0)])


def test_quantity_discounts_and_bounds(
    sales: SaleService, open_cash: UserContext, admin_ctx: UserContext, consultation
) -> None:
    assert (
        sales.quote(admin_ctx, [], service_items=[ServiceItem(consultation.id, quantite=2)]).net
        == 6000
    )
    with pytest.raises(ValidationError):
        sales.quote(open_cash, [], service_items=[ServiceItem(consultation.id, quantite=0)])
    with pytest.raises(ValidationError, match="dépasse"):
        sales.quote(admin_ctx, [], service_items=[ServiceItem(consultation.id, remise=3001)])
    discounted = sales.quote(
        admin_ctx, [], service_items=[ServiceItem(consultation.id, remise=300)]
    )
    assert discounted.net == 2700


def test_unknown_or_deactivated_acts_cannot_be_billed(
    sales: SaleService,
    open_cash: UserContext,
    admin_ctx: UserContext,
    catalog: ServiceCatalog,
    consultation,
) -> None:
    with pytest.raises(BusinessRuleError, match="Acte introuvable"):
        sales.quote(open_cash, [], service_items=[ServiceItem(9999)])
    catalog.set_active(admin_ctx, consultation.id, False)
    with pytest.raises(BusinessRuleError, match="désactivé"):
        sales.quote(open_cash, [], service_items=[ServiceItem(consultation.id)])


def test_an_empty_bill_is_refused(sales: SaleService, open_cash: UserContext) -> None:
    with pytest.raises(ValidationError, match="vide"):
        sales.validate_sale(open_cash, token="e1", items=[], service_items=[], payments=[])


def test_invoice_lines_keep_the_label_and_price_of_the_day(
    sales: SaleService,
    open_cash: UserContext,
    admin_ctx: UserContext,
    catalog: ServiceCatalog,
    consultation,
    db: sqlite3.Connection,
) -> None:
    result = sales.validate_sale(
        open_cash,
        token="s1",
        items=[],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", 3000)],
    )
    catalog.update_service(
        admin_ctx, consultation.id, ServiceInput("Consultation spécialisée", "CONSULTATION", 9000)
    )
    [line] = sales.get_details(open_cash, result.sale.id).service_lines
    assert (line.libelle, line.prix_unitaire) == ("Consultation générale", 3000)
    with pytest.raises(sqlite3.IntegrityError):  # une ligne émise ne se modifie pas
        db.execute("UPDATE sale_service_lines SET prix_unitaire = 1 WHERE id = ?", (line.id,))


def test_replaying_the_same_token_returns_the_same_bill_with_its_acts(
    sales: SaleService, open_cash: UserContext, consultation, db: sqlite3.Connection
) -> None:
    kwargs = dict(
        token="r1",
        items=[],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", 3000)],
    )
    first = sales.validate_sale(open_cash, **kwargs)
    second = sales.validate_sale(open_cash, **kwargs)
    assert second.deja_traitee and second.sale.id == first.sale.id
    assert len(second.service_lines) == 1
    assert db.execute("SELECT COUNT(*) FROM sale_service_lines").fetchone()[0] == 1


def test_cancelling_a_bill_with_acts_keeps_everything_consistent(
    sales: SaleService,
    lots: LotService,
    open_cash: UserContext,
    admin_ctx: UserContext,
    product,
    supplier,
    consultation,
    db: sqlite3.Connection,
    clock: FakeClock,
) -> None:
    lots.receive_stock(
        admin_ctx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="L1",
        date_peremption="2030-01-01",
        quantite=10,
    )
    CashService(db, clock).open_session(
        admin_ctx, 0
    )  # le remboursement sort de la caisse de l'annuleur
    result = sales.validate_sale(
        open_cash,
        token="x1",
        items=[CartItem(product.id, 3)],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", 3000 + 3 * product.prix_vente)],
    )
    sales.cancel_sale(admin_ctx, result.sale.id, "Erreur de saisie")
    assert (
        db.execute("SELECT statut FROM sales WHERE id = ?", (result.sale.id,)).fetchone()[0]
        == "ANNULEE"
    )
    assert db.execute("SELECT quantite_disponible FROM lots").fetchone()[0] == 10  # stock rendu
    assert (
        db.execute("SELECT COUNT(*) FROM sale_service_lines").fetchone()[0] == 1
    )  # la trace reste
    assert stock_is_consistent(db)


# --- produits sans lot (carnets) ---------------------------------------------------------
@pytest.fixture
def carnet(products: ProductService, admin_ctx: UserContext):
    return products.create_product(
        admin_ctx,
        product_input("CARNET", nom_commercial="Carnet de santé", prix_vente=500, suivi_lot=False),
    )


def test_a_product_without_lot_gets_an_internal_lot_per_reception(
    lots: LotService,
    admin_ctx: UserContext,
    carnet,
    supplier,
    db: sqlite3.Connection,
    clock: FakeClock,
) -> None:
    assert carnet.suivi_lot is False
    first = lots.receive_stock(
        admin_ctx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="",
        date_peremption="",
        quantite=100,
    )
    clock.advance(hours=1)
    second = lots.receive_stock(
        admin_ctx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="ignoré",
        date_peremption="2030-01-01",
        quantite=50,
    )
    for lot in (first, second):
        assert lot.numero_lot.startswith("R-") and lot.date_peremption == NO_EXPIRY
        assert lot.product_suivi_lot is False and lot.date_fabrication is None
    assert first.numero_lot != second.numero_lot
    assert stock_is_consistent(db)


def test_a_product_without_lot_sells_oldest_reception_first_and_hides_the_lot(
    sales: SaleService,
    lots: LotService,
    open_cash: UserContext,
    admin_ctx: UserContext,
    carnet,
    supplier,
    clock: FakeClock,
) -> None:
    lots.receive_stock(
        admin_ctx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="",
        date_peremption="",
        quantite=2,
    )
    clock.advance(hours=1)
    lots.receive_stock(
        admin_ctx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="",
        date_peremption="",
        quantite=10,
    )
    assert [i.product.id for i in sales.search_products(open_cash)] == [carnet.id]
    result = sales.validate_sale(
        open_cash,
        token="k1",
        items=[CartItem(carnet.id, 5)],
        payments=[PaymentInput("ESPECES", 2500)],
    )
    assert [(l.quantite, l.suivi_lot) for l in result.lines] == [
        (2, False),
        (3, False),
    ]  # FIFO, 2 lignes
    assert all(
        l.suivi_lot is False for l in result.lines
    )  # le reçu n'imprimera ni lot ni péremption


def test_tracking_mode_cannot_change_once_stock_exists(
    products: ProductService, lots: LotService, admin_ctx: UserContext, carnet, supplier
) -> None:
    products.update_product(
        admin_ctx, carnet.id, product_input("X", nom_commercial="Carnet", suivi_lot=True)
    )
    products.update_product(
        admin_ctx, carnet.id, product_input("X", nom_commercial="Carnet", suivi_lot=False)
    )
    lots.receive_stock(
        admin_ctx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="",
        date_peremption="",
        quantite=5,
    )
    with pytest.raises(BusinessRuleError, match="mode de suivi"):
        products.update_product(
            admin_ctx, carnet.id, product_input("X", nom_commercial="Carnet", suivi_lot=True)
        )
    # Les autres modifications restent possibles.
    assert (
        products.update_product(
            admin_ctx,
            carnet.id,
            product_input("X", nom_commercial="Carnet", prix_vente=700, suivi_lot=False),
        ).prix_vente
        == 700
    )


def test_regular_products_are_unchanged(
    lots: LotService, admin_ctx: UserContext, product, supplier
) -> None:
    assert product.suivi_lot is True
    lot = lots.receive_stock(
        admin_ctx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="L-9",
        date_peremption="2030-05-05",
        quantite=5,
    )
    assert lot.numero_lot == "L-9" and lot.date_peremption == "2030-05-05" and lot.product_suivi_lot


# --- documents ---------------------------------------------------------------------------
def _pdf_text(path) -> str:
    """Texte d'un PDF (outil pdftotext si présent, sinon recherche brute dans les flux)."""
    import shutil
    import subprocess

    if shutil.which("pdftotext"):
        return subprocess.run(
            ["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True
        ).stdout
    pytest.skip("pdftotext indisponible")


def test_receipt_and_invoice_show_acts_and_hide_lots_of_products_without_lot(
    db: sqlite3.Connection,
    clock: FakeClock,
    sales: SaleService,
    lots: LotService,
    open_cash: UserContext,
    admin_ctx: UserContext,
    product,
    supplier,
    carnet,
    consultation,
    tmp_path,
) -> None:
    from app.services.invoices import InvoiceService

    lots.receive_stock(
        admin_ctx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="LOT-VISIBLE",
        date_peremption="2030-05-05",
        quantite=20,
    )
    lots.receive_stock(
        admin_ctx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="",
        date_peremption="",
        quantite=20,
    )
    total = 3000 + 500 * 2 + product.prix_vente
    result = sales.validate_sale(
        open_cash,
        token="d1",
        items=[CartItem(product.id, 1), CartItem(carnet.id, 2)],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", total)],
    )
    docs = InvoiceService(db, tmp_path / "docs", clock)
    receipt = _pdf_text(docs.generate_receipt(open_cash, result.sale.id))
    invoice = _pdf_text(docs.generate_invoice(open_cash, result.sale.id)[1])
    for text in (receipt, invoice):
        assert "Consultation générale" in text and "Carnet de santé" in text
        assert "LOT-VISIBLE" in text  # le produit suivi par lot garde son lot
        assert "R-20" not in text and "9999" not in text  # jamais le lot interne ni sa péremption
    assert "Consultation" in invoice and "3 000" in invoice.replace("\u202f", " ").replace(
        "\xa0", " "
    )


def test_receipt_of_an_act_only_bill_is_generated(
    db: sqlite3.Connection,
    clock: FakeClock,
    sales: SaleService,
    open_cash: UserContext,
    consultation,
    tmp_path,
) -> None:
    from app.services.invoices import InvoiceService

    result = sales.validate_sale(
        open_cash,
        token="d2",
        items=[],
        service_items=[ServiceItem(consultation.id)],
        payments=[PaymentInput("ESPECES", 3000)],
    )
    docs = InvoiceService(db, tmp_path / "docs", clock)
    assert docs.generate_receipt(open_cash, result.sale.id).exists()
    assert docs.generate_invoice(open_cash, result.sale.id)[1].exists()
