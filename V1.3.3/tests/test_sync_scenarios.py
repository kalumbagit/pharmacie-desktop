"""Parcours complets sur DEUX POSTES NEUFS (aucune donnée au départ, comme à la première
installation) : tout ce que fait un poste doit se retrouver à l'identique sur l'autre."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("pgserver")

from app.core.database import connect, migrate  # noqa: E402
from app.core.security import Permission, UserContext  # noqa: E402
from app.core.sync_client import SyncEngine  # noqa: E402
from app.core.sync_spec import SNAPSHOT_ORDER  # noqa: E402
from app.core.sync_state import (  # noqa: E402
    enroll_device,
    insert_row,
    list_rejects,
    requeue_push_rejects,
)
from app.repositories import StatsRepository  # noqa: E402
from app.services.actes import ServiceCatalog, ServiceInput  # noqa: E402
from app.services.cash import CashService  # noqa: E402
from app.services.invoices import InvoiceService  # noqa: E402
from app.services.lots import LotService  # noqa: E402
from app.services.products import ProductInput, ProductService  # noqa: E402
from app.services.sales import CartItem, PaymentInput, SaleService, ServiceItem  # noqa: E402
from app.services.suppliers import SupplierInput, SupplierService  # noqa: E402
from tests.test_sync_engine import (  # noqa: E402
    FAR,
    ClientTransport,
    assert_same_data,
    rows,
)
from tests.test_sync_server import pg, server_db, sql, srv  # noqa: E402,F401

CATEGORY = "Antalgiques et antipyrétiques"  # donnée de départ : le serveur doit la connaître


def fresh(srv, code, role):
    conn = connect(":memory:")
    migrate(conn)
    enroll_device(conn, code, role)  # base neuve : rien n'est envoyé à l'activation
    return conn, SyncEngine(conn, ClientTransport(srv, code))


def everyone(*engines, rounds=3):
    for _ in range(rounds):
        for engine in engines:
            engine.run_once()


def context(user_id, role="ADMIN"):
    return UserContext(user_id, "u", "U", role, frozenset(p.value for p in Permission))


@pytest.fixture
def stations(srv):  # noqa: F811
    admin, admin_engine = fresh(srv, "admin-1", "ADMIN")
    clinic, clinic_engine = fresh(srv, "clinique-1", "CLINIQUE")
    return admin, admin_engine, clinic, clinic_engine


def prepare_catalog(admin, quantity=100):
    """Comptes, produit (catégorie de départ), fournisseur et lot créés sur le poste admin."""
    admin_id = insert_row(
        admin,
        "users",
        {"identifiant": "admin", "nom": "ALIMA", "prenom": "", "password_hash": "h", "role_id": 1},
    )
    pharm_id = insert_row(
        admin,
        "users",
        {
            "identifiant": "keh",
            "nom": "keh",
            "prenom": "",
            "password_hash": "h",
            "role_id": 2,
            "created_by": admin_id,
        },
    )
    actx = context(admin_id)
    product = ProductService(admin).create_product(
        actx, ProductInput(nom_commercial="Paracétamol 500", categorie=CATEGORY, prix_vente=500)
    )
    supplier = SupplierService(admin).create_supplier(actx, SupplierInput(nom="ali"))
    lot = LotService(admin).receive_stock(
        actx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="L-B",
        date_peremption=FAR(400),
        quantite=quantity,
    )
    return actx, admin_id, pharm_id, product, supplier, lot


def test_full_workflow_on_two_new_stations_ends_identical(stations, srv, tmp_path):  # noqa: F811
    admin, admin_engine, clinic, clinic_engine = stations
    actx, admin_id, pharm_id, product, supplier, _ = prepare_catalog(admin, quantity=100)
    lots = LotService(admin)
    lot_a = lots.receive_stock(
        actx,
        product_id=product.id,
        supplier_id=supplier.id,
        numero_lot="L-A",
        date_peremption=FAR(200),
        quantite=3,
    )
    everyone(admin_engine, clinic_engine)

    # --- la pharmacienne vend : payée, à crédit puis soldée, annulée ; facture ; clôture
    pctx = context(pharm_id, "PHARMACIEN")
    cash, sales = CashService(clinic), SaleService(clinic)
    session = cash.open_session(pctx, 0)
    paid = sales.validate_sale(
        pctx, token="t1", items=[CartItem(product.id, 1)], payments=[PaymentInput("ESPECES", 500)]
    )
    credit = sales.validate_sale(
        pctx,
        token="t2",
        items=[CartItem(product.id, 5)],  # à cheval sur 2 lots
        payments=[PaymentInput("ESPECES", 1000)],
        client_nom="Mme Ndi",
    )
    cancelled = sales.validate_sale(
        pctx,
        token="t3",
        items=[CartItem(product.id, 1)],
        payments=[PaymentInput("MOBILE_MONEY", 500)],
    )
    sales.cancel_sale(pctx, cancelled.sale.id, "Erreur de caisse")
    InvoiceService(clinic, tmp_path / "docs").generate_invoice(pctx, paid.sale.id)
    # --- pendant ce temps, l'admin corrige et réapprovisionne
    lots.add_to_lot(actx, lot_a.id, quantite=10, prix_achat_total=700)
    lots.update_lot(
        actx,
        lot_a.id,
        numero_lot="L-A",
        supplier_id=supplier.id,
        date_peremption=lot_a.date_peremption,
        date_reception=lot_a.date_reception,
        prix_achat_total=2500,
        motif="Prix corrigé",
    )
    ProductService(admin).update_product(
        actx,
        product.id,
        ProductInput(nom_commercial="Paracétamol 500 mg", categorie=CATEGORY, prix_vente=550),
    )
    everyone(admin_engine, clinic_engine)

    # --- le crédit est soldé plus tard, la caisse clôturée
    sales.record_payment(
        pctx, credit.sale.id, "MOBILE_MONEY", 1500
    )  # solde : 5 x 500 - 1000 déjà payés
    cash.close_session(pctx, session.id, 1500)
    everyone(admin_engine, clinic_engine)

    # ---------- vérifications ----------
    assert list_rejects(admin) == [] and list_rejects(clinic) == [], [
        dict(r) for r in list_rejects(admin) + list_rejects(clinic)
    ]
    assert sql("SELECT COUNT(*) AS n FROM change_log WHERE status = 'REJECTED'")[0]["n"] == 0
    assert_same_data(clinic, admin)
    for table in SNAPSHOT_ORDER:  # le serveur contient la même chose
        assert sql(f'SELECT COUNT(*) AS n FROM "{table}"')[0]["n"] == len(rows(clinic, table)), (
            table
        )
    # Les chiffres que l'admin voit (créances, ventes) sont ceux de la pharmacie.
    assert StatsRepository(admin).receivables() == StatsRepository(clinic).receivables() == (0, 0)
    assert (
        admin.execute("SELECT statut FROM sales WHERE id = ?", (cancelled.sale.id,)).fetchone()[0]
        == "ANNULEE"
    )
    assert admin.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1
    assert admin.execute("SELECT nom_commercial, prix_vente FROM products").fetchone()[:] == (
        "Paracétamol 500 mg",
        550,
    )


def test_both_stations_sell_at_the_same_time_without_number_collisions(stations):
    """Le cas rencontré en usage réel : l'admin ET la pharmacienne vendent hors synchronisation,
    puis chacun reçoit la vente de l'autre (UNIQUE constraint failed: sales.numero_vente)."""
    admin, admin_engine, clinic, clinic_engine = stations
    actx, admin_id, pharm_id, product, _, _ = prepare_catalog(admin)
    everyone(admin_engine, clinic_engine)

    pctx = context(pharm_id, "PHARMACIEN")
    CashService(clinic).open_session(pctx, 0)
    CashService(admin).open_session(actx, 0)
    clinic_sale = SaleService(clinic).validate_sale(
        pctx, token="c1", items=[CartItem(product.id, 1)], payments=[PaymentInput("ESPECES", 500)]
    )
    admin_sale = SaleService(admin).validate_sale(
        actx, token="a1", items=[CartItem(product.id, 2)], payments=[PaymentInput("ESPECES", 1000)]
    )
    assert clinic_sale.sale.numero_vente != admin_sale.sale.numero_vente

    everyone(clinic_engine, admin_engine)
    # Chacun peut ENCORE vendre après avoir reçu la vente de l'autre.
    SaleService(clinic).validate_sale(
        pctx, token="c2", items=[CartItem(product.id, 1)], payments=[PaymentInput("ESPECES", 500)]
    )
    SaleService(admin).validate_sale(
        actx, token="a2", items=[CartItem(product.id, 1)], payments=[PaymentInput("ESPECES", 500)]
    )
    everyone(clinic_engine, admin_engine)

    assert list_rejects(admin) == [] and list_rejects(clinic) == []
    assert_same_data(clinic, admin)
    numbers = [r[0] for r in clinic.execute("SELECT numero_vente FROM sales")]
    assert len(numbers) == len(set(numbers)) == 4
    assert StatsRepository(clinic).receivables() == StatsRepository(admin).receivables() == (0, 0)


def test_an_open_credit_sale_shows_as_a_receivable_on_both_stations(stations):
    """Le cas rapporté : une créance réelle apparaît des deux côtés, avec le MÊME montant."""
    admin, admin_engine, clinic, clinic_engine = stations
    actx, admin_id, pharm_id, product, _, _ = prepare_catalog(admin, quantity=50)
    everyone(admin_engine, clinic_engine)
    pctx = context(pharm_id, "PHARMACIEN")
    CashService(clinic).open_session(pctx, 0)
    SaleService(clinic).validate_sale(
        pctx,
        token="c1",
        items=[CartItem(product.id, 2)],
        payments=[PaymentInput("ESPECES", 400)],
        client_nom="Client",
    )
    everyone(clinic_engine, admin_engine)
    assert StatsRepository(clinic).receivables() == (1, 600)
    assert StatsRepository(admin).receivables() == (1, 600)


def test_changes_refused_for_a_temporary_reason_can_be_resent(stations):
    admin, admin_engine, clinic, clinic_engine = stations
    # Le parent (une catégorie) manque momentanément sur le serveur : le produit est refusé.
    with server_db.connect() as conn:
        conn.execute('DELETE FROM "categories" WHERE id = 3')
        conn.commit()
    uid = insert_row(
        admin,
        "users",
        {"identifiant": "a", "nom": "A", "prenom": "", "password_hash": "h", "role_id": 1},
    )
    insert_row(
        admin,
        "products",
        {
            "code": "P1",
            "nom_commercial": "X",
            "prix_vente": 1,
            "categorie_id": 3,
            "created_by": uid,
        },
    )
    report = admin_engine.run_once()
    assert report.push_rejected == 1 and [r["table_name"] for r in list_rejects(admin)] == [
        "products"
    ]
    # La cause disparaît (catégorie de nouveau connue du serveur) : on renvoie.
    with server_db.connect() as conn:
        conn.execute("INSERT INTO \"categories\" (id, nom) VALUES (3, 'Antipaludiques')")
        conn.commit()
    assert requeue_push_rejects(admin) == 1
    assert list_rejects(admin) == []  # le refus est marqué comme examiné
    report = admin_engine.run_once()
    assert report.push_rejected == 0 and report.pushed == 1
    clinic_engine.run_once()
    assert clinic.execute("SELECT code FROM products").fetchone()[0] == "P1"


def test_receipt_and_invoice_work_for_a_user_without_first_name(stations, tmp_path):
    admin, _, _, _ = stations
    actx, admin_id, _, product, _, _ = prepare_catalog(admin)
    nameless = insert_row(
        admin, "users", {"identifiant": "sans", "nom": "Sans", "password_hash": "h", "role_id": 2}
    )  # prénom NULL
    nctx = context(nameless, "PHARMACIEN")
    CashService(admin).open_session(nctx, 0)
    sale = SaleService(admin).validate_sale(
        nctx, token="n1", items=[CartItem(product.id, 1)], payments=[PaymentInput("ESPECES", 500)]
    )
    docs = InvoiceService(admin, tmp_path / "docs")
    assert docs.generate_receipt(nctx, sale.sale.id).exists()
    assert docs.generate_invoice(nctx, sale.sale.id)[1].exists()


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Constat : le code produit (MED-000001...) vient d'un compteur LOCAL ; deux postes qui "
        "créent un produit hors ligne produisent le même code et le second est refusé."
    ),
)
def test_two_stations_creating_products_offline_do_not_collide(stations):
    admin, admin_engine, clinic, clinic_engine = stations
    actx, admin_id, pharm_id, _, _, _ = prepare_catalog(admin)
    everyone(admin_engine, clinic_engine)
    ProductService(admin).create_product(actx, ProductInput(nom_commercial="A", prix_vente=1))
    ProductService(clinic).create_product(
        context(pharm_id), ProductInput(nom_commercial="B", prix_vente=1)
    )
    everyone(admin_engine, clinic_engine)
    assert list_rejects(admin) == [] and list_rejects(clinic) == []


def test_acts_and_products_without_lot_travel_between_stations(stations):
    admin, admin_engine, clinic, clinic_engine = stations
    actx, admin_id, pharm_id, product, supplier, _ = prepare_catalog(admin)
    # L'admin prépare le catalogue d'actes et un carnet sans lot.
    catalog = ServiceCatalog(admin)
    consult = catalog.create_service(
        actx, ServiceInput("Consultation générale", "CONSULTATION", 3000)
    )
    forfait = catalog.create_service(
        actx, ServiceInput("Accouchement normal", "MATERNITE", 50000, prix_modifiable=True)
    )
    carnet = ProductService(admin).create_product(
        actx, ProductInput(nom_commercial="Carnet de santé", prix_vente=500, suivi_lot=False)
    )
    LotService(admin).receive_stock(
        actx,
        product_id=carnet.id,
        supplier_id=supplier.id,
        numero_lot="",
        date_peremption="",
        quantite=40,
    )
    everyone(admin_engine, clinic_engine)

    # La clinique facture produit + carnet + consultation + accouchement (prix saisi), payé en partie.
    pctx = context(pharm_id, "PHARMACIEN")
    CashService(clinic).open_session(pctx, 0)
    total = 1 * product.prix_vente + 2 * 500 + 3000 + 65000
    SaleService(clinic).validate_sale(
        pctx,
        token="m1",
        items=[CartItem(product.id, 1), CartItem(carnet.id, 2)],
        service_items=[ServiceItem(consult.id), ServiceItem(forfait.id, prix_unitaire=65000)],
        payments=[PaymentInput("ESPECES", 40000)],
        client_nom="Mme Ndi",
    )
    everyone(clinic_engine, admin_engine)

    assert list_rejects(admin) == [] and list_rejects(clinic) == []
    assert sql("SELECT COUNT(*) AS n FROM change_log WHERE status = 'REJECTED'")[0]["n"] == 0
    assert_same_data(clinic, admin)
    assert admin.execute("SELECT COUNT(*) FROM sale_service_lines").fetchone()[0] == 2
    assert [r[0] for r in admin.execute("SELECT suivi_lot FROM products ORDER BY id")] == [1, 0]
    assert stock_of(admin, carnet.id) == stock_of(clinic, carnet.id) == 38
    assert (
        StatsRepository(admin).receivables()
        == StatsRepository(clinic).receivables()
        == (1, total - 40000)
    )
    for table in ("services", "sale_service_lines"):
        assert sql(f'SELECT COUNT(*) AS n FROM "{table}"')[0]["n"] == len(rows(clinic, table)) > 0


def stock_of(conn, product_id):
    return conn.execute(
        "SELECT SUM(quantite_disponible) FROM lots WHERE product_id = ?", (product_id,)
    ).fetchone()[0]
