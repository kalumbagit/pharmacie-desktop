"""Étape 1 de la synchronisation : journal des changements, identité du poste, plages d'ids."""

from __future__ import annotations

import json
import shutil
from datetime import date, timedelta

import pytest

from app.core.database import MIGRATIONS_DIR, connect, discover, migrate
from app.core.security import Permission, UserContext
from app.core.sync_spec import SNAPSHOT_ORDER
from app.core.sync_state import (
    SyncError,
    allocate_id,
    applying_remote,
    enroll_device,
    insert_row,
    pending_count,
    status,
)
from app.services.cash import CashService
from app.services.lots import LotService
from app.services.sales import CartItem, SaleService


def _seed(conn) -> UserContext:
    role_id = conn.execute("SELECT id FROM roles LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO users (identifiant, nom, prenom, password_hash, role_id) "
        "VALUES ('a', 'Dupont', 'Jean', 'hash-secret', ?)",
        (role_id,),
    )
    conn.execute(
        "INSERT INTO products (code, nom_commercial, prix_vente) VALUES ('P1', 'Para', 150)"
    )
    conn.execute("INSERT INTO suppliers (nom) VALUES ('F1')")
    return UserContext(1, "a", "A", "ADMIN", frozenset(p.value for p in Permission))


@pytest.fixture
def conn():
    c = connect(":memory:")
    migrate(c)
    return c


@pytest.fixture
def ctx(conn):
    return _seed(conn)


def _peremption(days: int = 400) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _outbox(conn):
    return [
        (r["table_name"], r["op"], json.loads(r["payload"]))
        for r in conn.execute("SELECT * FROM sync_outbox ORDER BY seq")
    ]


def test_nothing_captured_while_disabled(conn, ctx):
    LotService(conn).receive_stock(
        ctx,
        product_id=1,
        supplier_id=1,
        numero_lot="L1",
        date_peremption=_peremption(),
        quantite=10,
    )
    assert pending_count(conn) == 0
    assert status(conn).enabled is False


def test_enroll_queues_existing_rows_in_dependency_order(conn, ctx):
    LotService(conn).receive_stock(
        ctx,
        product_id=1,
        supplier_id=1,
        numero_lot="L1",
        date_peremption=_peremption(),
        quantite=10,
    )
    queued = enroll_device(conn, "clinique-1", "CLINIQUE")
    rows = _outbox(conn)
    assert queued == len(rows) > 0
    order = [t for t, _op, _p in rows]
    assert order == sorted(order, key=SNAPSHOT_ORDER.index)  # tables dans l'ordre des FK
    assert all(op == "I" for _t, op, _p in rows)
    st = status(conn)
    assert (st.enabled, st.role, st.device_code, st.id_offset) == (
        True,
        "CLINIQUE",
        "clinique-1",
        0,
    )


def test_excluded_columns_never_leave_the_device(conn, ctx):
    LotService(conn).receive_stock(
        ctx,
        product_id=1,
        supplier_id=1,
        numero_lot="L1",
        date_peremption=_peremption(),
        quantite=10,
    )
    enroll_device(conn, "clinique-1", "CLINIQUE")
    by_table = {t: p for t, _op, p in _outbox(conn) if t in ("lots", "users")}
    assert "quantite_disponible" not in by_table["lots"]
    assert by_table["lots"]["quantite_recue"] == 10
    for secret in ("failed_attempts", "locked_until", "last_login_at"):
        assert secret not in by_table["users"]


def test_changes_are_captured_after_enrollment(conn, ctx):
    enroll_device(conn, "clinique-1", "CLINIQUE")
    base = pending_count(conn)
    svc = LotService(conn)
    lot = svc.receive_stock(
        ctx,
        product_id=1,
        supplier_id=1,
        numero_lot="L1",
        date_peremption=_peremption(),
        quantite=10,
        prix_achat_total=1000,
    )
    tables = [t for t, _op, _p in _outbox(conn)][base:]
    assert tables.count("lots") == 1  # une insertion, pas de mise à jour parasite
    assert tables.count("stock_movements") == 1
    # La mise à jour automatique de la quantité par le trigger de mouvement n'est PAS envoyée.
    assert all(op == "I" for _t, op, _p in _outbox(conn)[base:])
    svc.add_to_lot(ctx, lot.id, quantite=5, prix_achat_total=600)
    after = _outbox(conn)[base:]
    updates = [(t, p) for t, op, p in after if op == "U"]
    assert [t for t, _ in updates] == ["lots"]  # prix_achat_total / quantite_recue ont changé
    assert updates[0][1]["prix_achat_total"] == 1600


def test_update_without_real_change_is_not_captured(conn, ctx):
    enroll_device(conn, "clinique-1", "CLINIQUE")
    base = pending_count(conn)  # envoi initial des lignes existantes
    conn.execute("UPDATE suppliers SET nom = nom WHERE id = 1")
    assert pending_count(conn) == base
    conn.execute("UPDATE suppliers SET nom = 'F1-bis' WHERE id = 1")
    assert [(t, op) for t, op, _p in _outbox(conn)][base:] == [("suppliers", "U")]


def test_applying_remote_suspends_capture(conn, ctx):
    enroll_device(conn, "clinique-1", "CLINIQUE")
    base = pending_count(conn)
    with applying_remote(conn):
        conn.execute("INSERT INTO suppliers (nom) VALUES ('Reçu du serveur')")
    assert pending_count(conn) == base
    conn.execute("INSERT INTO suppliers (nom) VALUES ('Local')")
    assert pending_count(conn) == base + 1  # la capture est bien réactivée


def test_sale_is_captured_with_its_lines_and_movements(conn, ctx):
    LotService(conn).receive_stock(
        ctx,
        product_id=1,
        supplier_id=1,
        numero_lot="L1",
        date_peremption=_peremption(),
        quantite=10,
    )
    enroll_device(conn, "clinique-1", "CLINIQUE")
    conn.execute("UPDATE sync_outbox SET sent_at = '2026-01-01T00:00:00Z'")  # file purgée
    CashService(conn).open_session(ctx, 0)
    SaleService(conn).validate_sale(
        ctx, token="t1", items=[CartItem(1, 2)], payments=[], client_nom="Client"
    )
    pending = [
        (r["table_name"], r["op"])
        for r in conn.execute("SELECT table_name, op FROM sync_outbox WHERE sent_at IS NULL")
    ]
    assert ("cash_sessions", "I") in pending
    assert ("sales", "I") in pending
    assert ("sale_lines", "I") in pending
    assert ("stock_movements", "I") in pending
    # Le trigger qui décompte le stock ne génère aucune mise à jour de `lots` à envoyer.
    assert ("lots", "U") not in pending


def test_admin_ids_start_in_their_own_range(conn, ctx):
    enroll_device(conn, "admin-1", "ADMIN")
    conn.execute(
        "INSERT INTO products (code, nom_commercial, prix_vente) VALUES ('P9', 'Admin', 1)"
    )
    new_id = conn.execute("SELECT id FROM products WHERE code = 'P9'").fetchone()[0]
    assert new_id == 1_000_000_001
    # Les lignes existantes ne changent pas.
    assert conn.execute("SELECT id FROM products WHERE code = 'P1'").fetchone()[0] == 1
    # Une ligne reçue avec un identifiant explicite plus petit n'abaisse pas la séquence.
    with applying_remote(conn):
        conn.execute("INSERT INTO suppliers (id, nom) VALUES (500, 'Clinique')")
    conn.execute("INSERT INTO suppliers (nom) VALUES ('Admin-2')")
    assert conn.execute("SELECT MAX(id) FROM suppliers").fetchone()[0] > 1_000_000_000


def test_ids_are_left_to_sqlite_until_sync_is_enabled(conn, ctx):
    assert allocate_id(conn, "products") is None
    new_id = insert_row(conn, "products", {"code": "Q1", "nom_commercial": "Q", "prix_vente": 1})
    assert new_id == 2  # AUTOINCREMENT habituel (le produit P1 existe déjà)


def test_allocated_ids_ignore_rows_received_from_the_other_range(conn, ctx):
    enroll_device(conn, "clinique-1", "CLINIQUE")
    assert allocate_id(conn, "suppliers") == 2
    with applying_remote(conn):
        conn.execute("INSERT INTO suppliers (id, nom) VALUES (1000000007, 'Reçu')")
    assert allocate_id(conn, "suppliers") == 2  # la plage de l'autre poste ne compte pas
    assert insert_row(conn, "suppliers", {"nom": "Local"}) == 2
    assert allocate_id(conn, "suppliers") == 3


def test_cannot_enroll_twice_or_with_bad_input(conn, ctx):
    with pytest.raises(SyncError):
        enroll_device(conn, "", "CLINIQUE")
    with pytest.raises(SyncError):
        enroll_device(conn, "x", "INCONNU")
    enroll_device(conn, "clinique-1", "CLINIQUE")
    with pytest.raises(SyncError):
        enroll_device(conn, "clinique-1", "CLINIQUE")


def test_later_migrations_apply_on_a_database_at_version_4(tmp_path):
    old = tmp_path / "migrations_v4"
    old.mkdir()
    for path in MIGRATIONS_DIR.glob("000[1-4]_*.sql"):
        shutil.copy(path, old / path.name)
    c = connect(tmp_path / "existing.db")
    assert migrate(c, old) == [1, 2, 3, 4]
    _seed(c)
    # Données écrites par l'ancienne version (avant `suivi_lot`) : on les crée en SQL direct.
    c.execute(
        "INSERT INTO lots (product_id, supplier_id, numero_lot, date_reception, date_peremption, "
        "quantite_recue) VALUES (1, 1, 'L1', date('now'), ?, 10)",
        (_peremption(),),
    )
    c.execute(
        "INSERT INTO stock_movements (type, product_id, lot_id, quantite_signee, user_id) "
        "VALUES ('STOCK_INITIAL', 1, 1, 10, 1)"
    )
    later = [m.version for m in discover() if m.version > 4]
    assert later[:4] == [5, 6, 7, 8]
    assert migrate(c) == later  # mise à jour d'une base existante
    assert c.execute("SELECT COUNT(*) FROM lots").fetchone()[0] == 1
    assert c.execute("SELECT quantite_disponible FROM lots").fetchone()[0] == 10
    # Les produits existants restent suivis par lot, comme avant la migration.
    assert c.execute("SELECT suivi_lot FROM products").fetchone()[0] == 1
    assert pending_count(c) == 0


def test_generated_migration_is_up_to_date():
    from tools.gen_sync_sql import TARGET, generate

    assert TARGET.read_text(encoding="utf-8") == generate()


def test_upgrading_a_station_that_already_synchronizes(tmp_path):
    """Cas réel : poste déjà rattaché au serveur (migrations 1 à 6) qui reçoit les migrations 7
    et 8. La capture continue, `suivi_lot` part désormais avec les produits et les nouvelles
    tables (actes) sont capturées."""
    old = tmp_path / "migrations_v6"
    old.mkdir()
    for path in MIGRATIONS_DIR.glob("000[1-6]_*.sql"):
        shutil.copy(path, old / path.name)
    c = connect(tmp_path / "synced.db")
    assert migrate(c, old) == [1, 2, 3, 4, 5, 6]
    _seed(c)
    enroll_device(c, "clinique-1", "CLINIQUE")
    c.execute("UPDATE sync_outbox SET sent_at = '2026-01-01T00:00:00Z'")  # file déjà envoyée

    assert migrate(c)[:2] == [7, 8]  # puis les suivantes, quelles qu'elles soient

    c.execute("UPDATE products SET prix_vente = 123 WHERE id = 1")
    c.execute(
        "INSERT INTO services (libelle, departement, prix) VALUES ('Consultation', 'CONSULTATION', 3000)"
    )
    pending = {
        (r["table_name"], r["op"]): json.loads(r["payload"])
        for r in c.execute("SELECT * FROM sync_outbox WHERE sent_at IS NULL")
    }
    assert pending[("products", "U")]["suivi_lot"] == 1
    assert pending[("products", "U")]["prix_vente"] == 123
    assert pending[("services", "I")]["libelle"] == "Consultation"
    assert status(c).enabled and status(c).role == "CLINIQUE"
