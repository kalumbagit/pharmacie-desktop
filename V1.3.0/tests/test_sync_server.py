"""Serveur de synchronisation : API + PostgreSQL réel (pgserver embarqué), alimenté avec le
vrai journal d'un poste SQLite."""

from __future__ import annotations

import json
import os
from datetime import date, timedelta

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("psycopg")
pgserver = pytest.importorskip("pgserver")

from fastapi.testclient import TestClient  # noqa: E402
from sync_server import db as server_db  # noqa: E402
from sync_server.api import app  # noqa: E402
from sync_server.migrate import init_db  # noqa: E402
from sync_server.security import hash_token, new_token  # noqa: E402

from app.core.database import connect, migrate  # noqa: E402
from app.core.security import Permission, UserContext  # noqa: E402
from app.core.sync_spec import SNAPSHOT_ORDER  # noqa: E402
from app.core.sync_state import enroll_device  # noqa: E402
from app.services.cash import CashService  # noqa: E402
from app.services.lots import LotService  # noqa: E402
from app.services.sales import CartItem, SaleService  # noqa: E402


# --- infrastructure ---------------------------------------------------------------------
@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    server = pgserver.get_server(tmp_path_factory.mktemp("pgdata"))
    os.environ["DATABASE_URL"] = server.get_uri()
    return server


@pytest.fixture
def srv(pg):
    """Base serveur vierge + deux postes (clinique, admin) avec leurs jetons."""
    with server_db.connect() as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.commit()
        init_db(conn)
        tokens = {}
        for code, role in (("clinique-1", "CLINIQUE"), ("admin-1", "ADMIN")):
            tokens[code] = new_token()
            conn.execute(
                "INSERT INTO devices (code, role, token_hash) VALUES (%s, %s, %s)",
                (code, role, hash_token(tokens[code])),
            )
        conn.commit()
    client = TestClient(app)
    client.tokens = tokens  # type: ignore[attr-defined]
    return client


def auth(client, code="clinique-1"):
    return {"Authorization": f"Bearer {client.tokens[code]}"}


def sql(query, params=()):
    with server_db.connect() as conn:
        return conn.execute(query, params).fetchall()


def clinic_db():
    """Base de poste réelle : un produit vendu sur deux lots, puis synchronisation activée."""
    conn = connect(":memory:")
    migrate(conn)
    role_id = conn.execute("SELECT id FROM roles LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO users (identifiant, nom, prenom, password_hash, role_id) "
        "VALUES ('a', 'Dupont', 'Jean', 'h', ?)",
        (role_id,),
    )
    conn.execute("INSERT INTO categories (nom) VALUES ('Antalgiques')")
    conn.execute(
        "INSERT INTO products (code, nom_commercial, prix_vente, categorie_id) "
        "VALUES ('P1', 'Para', 150, 1)"
    )
    conn.execute("INSERT INTO suppliers (nom, created_by) VALUES ('F1', 1)")
    conn.commit()
    ctx = UserContext(1, "a", "A", "ADMIN", frozenset(p.value for p in Permission))
    lots = LotService(conn)
    far = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731
    lots.receive_stock(
        ctx, product_id=1, supplier_id=1, numero_lot="A", date_peremption=far(200), quantite=3
    )
    lots.receive_stock(
        ctx, product_id=1, supplier_id=1, numero_lot="B", date_peremption=far(400), quantite=10
    )
    enroll_device(conn, "clinique-1", "CLINIQUE")
    CashService(conn).open_session(ctx, 0)
    SaleService(conn).validate_sale(
        ctx, token="t1", items=[CartItem(1, 5)], payments=[], client_nom="X"
    )
    return conn


def outbox(conn):
    return [
        {
            "seq": r["seq"],
            "table": r["table_name"],
            "row_id": r["row_id"],
            "op": r["op"],
            "payload": json.loads(r["payload"]),
        }
        for r in conn.execute("SELECT * FROM sync_outbox ORDER BY seq")
    ]


def push_all(client, changes, code="clinique-1", batch=500):
    results = []
    for i in range(0, len(changes), batch):
        r = client.post(
            "/v1/sync/push", json={"changes": changes[i : i + batch]}, headers=auth(client, code)
        )
        assert r.status_code == 200, r.text
        results.append(r.json())
    return results


# --- authentification -------------------------------------------------------------------
def test_health_is_public_but_sync_needs_a_valid_token(srv):
    assert srv.get("/health").json() == {"status": "ok"}
    assert srv.get("/v1/sync/pull").status_code == 401
    assert srv.get("/v1/sync/pull", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert srv.get("/v1/whoami", headers=auth(srv)).json()["code"] == "clinique-1"


def test_revoked_device_is_refused(srv):
    sql_conn = server_db.connect()
    sql_conn.execute("UPDATE devices SET active = FALSE WHERE code = 'clinique-1'")
    sql_conn.commit()
    sql_conn.close()
    assert srv.get("/v1/whoami", headers=auth(srv)).status_code == 401


# --- aller-retour avec un vrai poste ----------------------------------------------------
def test_real_clinic_snapshot_is_accepted_and_mirrored(srv):
    conn = clinic_db()
    changes = outbox(conn)
    results = push_all(srv, changes, batch=7)  # petits paquets : on traverse plusieurs requêtes
    assert sum(r["applied"] for r in results) == len(changes)
    assert all(not r["rejected"] for r in results), [
        r["rejected"] for r in results if r["rejected"]
    ]
    for table in SNAPSHOT_ORDER:
        local = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        remote = sql(f'SELECT COUNT(*) AS n FROM "{table}"')[0]["n"]
        assert remote == local, table
    # Le lot est sur le serveur SANS quantité dérivée, mais avec la quantité reçue.
    lot = sql('SELECT * FROM "lots" WHERE numero_lot = %s', ("A",))[0]
    assert "quantite_disponible" not in lot and lot["quantite_recue"] == 3
    # Chaque ligne de vente garde son lot (traçabilité).
    lines = sql(
        'SELECT l.numero_lot FROM "sale_lines" s JOIN "lots" l ON l.id = s.lot_id ORDER BY l.numero_lot'
    )
    assert [r["numero_lot"] for r in lines] == ["A", "B"]


def test_resending_a_batch_is_idempotent(srv):
    changes = outbox(clinic_db())
    push_all(srv, changes)
    again = push_all(srv, changes)
    assert sum(r["applied"] for r in again) == 0
    assert sum(r["duplicates"] for r in again) == len(changes)
    assert sql("SELECT COUNT(*) AS n FROM change_log")[0]["n"] == len(changes)


def test_changes_must_be_in_increasing_order(srv):
    c = outbox(clinic_db())
    r = srv.post("/v1/sync/push", json={"changes": [c[1], c[0]]}, headers=auth(srv))
    assert r.status_code == 422


# --- refus ciblés -----------------------------------------------------------------------
def test_bad_changes_are_rejected_without_blocking_the_good_ones(srv):
    good = {
        "seq": 1,
        "table": "categories",
        "row_id": 101,
        "op": "I",
        "payload": {"id": 101, "nom": "OK"},
    }
    orphan = {  # lot inexistant -> clé étrangère
        "seq": 2,
        "table": "stock_movements",
        "row_id": 9,
        "op": "I",
        "payload": {"id": 9, "lot_id": 999, "product_id": 999},
    }
    unknown_col = {
        "seq": 3,
        "table": "categories",
        "row_id": 102,
        "op": "I",
        "payload": {"id": 102, "nom": "x", "zzz": 1},
    }
    unknown_tbl = {
        "seq": 4,
        "table": "pg_catalog.pg_class",
        "row_id": 1,
        "op": "I",
        "payload": {"id": 1},
    }
    mismatch = {
        "seq": 5,
        "table": "categories",
        "row_id": 103,
        "op": "I",
        "payload": {"id": 104, "nom": "y"},
    }
    last = {
        "seq": 6,
        "table": "categories",
        "row_id": 105,
        "op": "I",
        "payload": {"id": 105, "nom": "Fin"},
    }
    r = push_all(srv, [good, orphan, unknown_col, unknown_tbl, mismatch, last])[0]
    assert r["applied"] == 2
    assert sorted(x["seq"] for x in r["rejected"]) == [2, 3, 4, 5]
    assert {x["nom"] for x in sql('SELECT nom FROM "categories" WHERE id > 100')} == {"OK", "Fin"}
    statuses = {
        x["origin_seq"]: x["status"] for x in sql("SELECT origin_seq, status FROM change_log")
    }
    assert statuses == {
        1: "OK",
        2: "REJECTED",
        3: "REJECTED",
        4: "REJECTED",
        5: "REJECTED",
        6: "OK",
    }


def test_update_and_delete_are_applied(srv):
    ins = {
        "seq": 1,
        "table": "categories",
        "row_id": 101,
        "op": "I",
        "payload": {"id": 101, "nom": "A"},
    }
    upd = {
        "seq": 2,
        "table": "categories",
        "row_id": 101,
        "op": "U",
        "payload": {"id": 101, "nom": "B"},
    }
    push_all(srv, [ins, upd])
    assert sql('SELECT nom FROM "categories" WHERE id = 101')[0]["nom"] == "B"
    push_all(
        srv, [{"seq": 3, "table": "categories", "row_id": 101, "op": "D", "payload": {"id": 101}}]
    )
    assert sql('SELECT COUNT(*) AS n FROM "categories" WHERE id = 101')[0]["n"] == 0


def test_new_server_already_knows_the_starting_data(srv):
    """Sans cela, aucun poste n'ayant envoyé ces données, le serveur refuserait tout produit
    d'une catégorie et tout paiement (clé étrangère vers payment_methods)."""
    assert sql('SELECT COUNT(*) AS n FROM "categories"')[0]["n"] == 9
    methods = {r["code"] for r in sql('SELECT code FROM "payment_methods"')}
    assert methods == {"ESPECES", "MOBILE_MONEY", "CARTE", "VIREMENT", "AUTRE"}


# --- lecture par les autres postes ------------------------------------------------------
def test_other_device_pulls_everything_in_order_with_pagination(srv):
    conn = clinic_db()
    changes = outbox(conn)
    push_all(srv, changes)

    pulled, cursor = [], 0
    while True:
        r = srv.get(
            "/v1/sync/pull", params={"after": cursor, "limit": 10}, headers=auth(srv, "admin-1")
        )
        assert r.status_code == 200
        body = r.json()
        pulled += body["changes"]
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break
    assert len(pulled) == len(changes)
    seqs = [c["server_seq"] for c in pulled]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert [(c["table"], c["row_id"], c["op"]) for c in pulled] == [
        (c["table"], c["row_id"], c["op"]) for c in changes
    ]
    # Le curseur est bien en tête du journal : plus rien à recevoir.
    again = srv.get("/v1/sync/pull", params={"after": cursor}, headers=auth(srv, "admin-1")).json()
    assert again["changes"] == [] and again["has_more"] is False


def test_a_device_never_receives_its_own_changes_nor_rejected_ones(srv):
    ok = {
        "seq": 1,
        "table": "categories",
        "row_id": 101,
        "op": "I",
        "payload": {"id": 101, "nom": "A"},
    }
    bad = {
        "seq": 2,
        "table": "categories",
        "row_id": 102,
        "op": "I",
        "payload": {"id": 102, "nom": "A"},
    }  # nom en double
    r = push_all(srv, [ok, bad])[0]
    assert [x["seq"] for x in r["rejected"]] == [2]
    own = srv.get("/v1/sync/pull", headers=auth(srv, "clinique-1")).json()
    assert own["changes"] == []
    assert own["next_cursor"] >= 1  # le curseur avance quand même
    other = srv.get("/v1/sync/pull", headers=auth(srv, "admin-1")).json()
    assert [(c["table"], c["row_id"]) for c in other["changes"]] == [("categories", 101)]


def test_admin_change_reaches_the_clinic(srv):
    push_all(
        srv,
        [
            {
                "seq": 1,
                "table": "categories",
                "row_id": 1_000_000_001,
                "op": "I",
                "payload": {"id": 1_000_000_001, "nom": "Ajoutée par l'admin"},
            }
        ],
        code="admin-1",
    )
    got = srv.get("/v1/sync/pull", headers=auth(srv, "clinique-1")).json()["changes"]
    assert got[0]["payload"]["nom"] == "Ajoutée par l'admin"


# --- schémas ----------------------------------------------------------------------------
def test_generated_postgres_schema_is_up_to_date():
    from tools.gen_pg_schema import SEED_TARGET, TARGET, generate, generate_seed

    assert TARGET.read_text(encoding="utf-8") == generate()
    assert SEED_TARGET.read_text(encoding="utf-8") == generate_seed()


def test_server_schema_matches_the_station_schema(srv):
    """Garde-fou : toute colonne ou table ajoutée côté poste doit avoir sa migration serveur.
    Sans cela, le serveur refuserait les changements concernés (colonne inconnue)."""
    from app.core.database import connect, migrate
    from app.core.sync_spec import SYNC_TABLES, synced_columns

    station = connect(":memory:")
    migrate(station)
    for table in SYNC_TABLES:
        local = set(
            synced_columns(table, [r[1] for r in station.execute(f"PRAGMA table_info({table})")])
        )
        remote = {
            r["column_name"]
            for r in sql(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s",
                (table,),
            )
        }
        assert local == remote, f"{table} : poste {sorted(local ^ remote)} diffère du serveur"
