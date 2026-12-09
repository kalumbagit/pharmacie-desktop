"""Moteur de synchronisation côté poste : deux postes SQLite + un serveur PostgreSQL réel."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("pgserver")

from app.core.database import connect, migrate  # noqa: E402
from app.core.security import Permission, UserContext  # noqa: E402
from app.core.sync_client import (  # noqa: E402
    HttpTransport,
    SyncAuthError,
    SyncEngine,
    SyncNetworkError,
    SyncServerError,
    check_url,
)
from app.core.sync_spec import ID_RANGE_SIZE, SNAPSHOT_ORDER, synced_columns  # noqa: E402
from app.core.sync_state import enroll_device, insert_row, list_rejects, pending_count, status  # noqa: E402
from app.services.cash import CashService  # noqa: E402
from app.services.lots import LotService  # noqa: E402
from tests.test_sync_server import auth, clinic_db, pg, srv  # noqa: E402,F401

CTX = UserContext(1, "a", "A", "ADMIN", frozenset(p.value for p in Permission))
FAR = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731


class ClientTransport:
    """Branche le moteur sur l'API de test (même code que HttpTransport, sans réseau)."""

    def __init__(self, client, code):
        self.client, self.code, self.down = client, code, False

    def _check(self, r):
        if self.down:
            raise SyncNetworkError("coupure simulée")
        if r.status_code == 401:
            raise SyncAuthError("401")
        if r.status_code != 200:
            raise SyncServerError(r.text)
        return r.json()

    def get(self, path, params=None):
        if self.down:
            raise SyncNetworkError("coupure simulée")
        return self._check(
            self.client.get(path, params=params, headers=auth(self.client, self.code))
        )

    def post(self, path, body):
        if self.down:
            raise SyncNetworkError("coupure simulée")
        return self._check(self.client.post(path, json=body, headers=auth(self.client, self.code)))


@pytest.fixture
def clinic(srv):  # noqa: F811
    conn = clinic_db()
    # La session est clôturée : un nouveau poste doit pouvoir recevoir ces ventes quand même.
    CashService(conn).close_session(CTX, 1, 0)
    t = ClientTransport(srv, "clinique-1")
    return conn, SyncEngine(conn, t), t


@pytest.fixture
def admin(srv):  # noqa: F811
    conn = connect(":memory:")
    migrate(conn)
    enroll_device(conn, "admin-1", "ADMIN")
    t = ClientTransport(srv, "admin-1")
    return conn, SyncEngine(conn, t), t


def rows(conn, table):
    cols = synced_columns(table, [r[1] for r in conn.execute(f"PRAGMA table_info({table})")])
    return [tuple(r) for r in conn.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY id")]


def stock(conn):
    return {r[0]: r[1] for r in conn.execute("SELECT id, quantite_disponible FROM lots")}


def assert_same_data(a, b):
    for table in SNAPSHOT_ORDER:
        assert rows(a, table) == rows(b, table), table
    assert stock(a) == stock(b)


# --- amorçage ---------------------------------------------------------------------------
def test_new_admin_station_receives_exactly_the_clinic_data(clinic, admin):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, _ = admin
    c_engine.run_once()
    report = a_engine.run_once()
    assert report.apply_conflicts == 0, [dict(r) for r in list_rejects(a_conn)]
    assert_same_data(c_conn, a_conn)
    assert stock(a_conn) == {1: 0, 2: 8}  # lot A épuisé (3), lot B entamé (2 sur 10)
    # La traçabilité voyage : chaque ligne de vente garde son lot.
    lines = a_conn.execute(
        "SELECT l.numero_lot, s.quantite FROM sale_lines s JOIN lots l ON l.id = s.lot_id ORDER BY 1"
    ).fetchall()
    assert [(r[0], r[1]) for r in lines] == [("A", 3), ("B", 2)]
    # Ce que le poste vient de recevoir n'est PAS renvoyé au serveur.
    assert pending_count(a_conn) == 0


def test_second_cycle_is_a_noop(clinic, admin):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, _ = admin
    c_engine.run_once()
    a_engine.run_once()
    before = (status(a_conn).last_pulled_seq, rows(a_conn, "stock_movements"))
    r1, r2 = c_engine.run_once(), a_engine.run_once()
    assert (r1.pushed, r1.pulled, r2.pushed, r2.pulled) == (0, 0, 0, 0)
    assert before == (status(a_conn).last_pulled_seq, rows(a_conn, "stock_movements"))


# --- travail des deux côtés -------------------------------------------------------------
def test_both_stations_work_then_converge_with_disjoint_ids(clinic, admin):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, _ = admin
    c_engine.run_once()
    a_engine.run_once()

    # L'admin crée un produit et réceptionne un lot ; en même temps, la clinique encaisse
    # une autre vente sur le lot B (travail simultané hors ligne).
    pid = insert_row(
        a_conn,
        "products",
        {"code": "P2", "nom_commercial": "Amox", "prix_vente": 500, "created_by": 1},
    )
    assert pid > ID_RANGE_SIZE  # plage de l'admin
    LotService(a_conn).receive_stock(
        CTX, product_id=pid, supplier_id=1, numero_lot="X1", date_peremption=FAR(300), quantite=40
    )
    CashService(c_conn).open_session(CTX, 0)
    from app.services.sales import CartItem, SaleService

    SaleService(c_conn).validate_sale(
        CTX, token="t2", items=[CartItem(1, 4)], payments=[], client_nom="Y"
    )

    a_engine.run_once()
    c_engine.run_once()
    a_engine.run_once()  # l'admin reçoit la vente de la clinique

    assert_same_data(c_conn, a_conn)
    assert rows(c_conn, "products")[-1][1] == "P2"  # la clinique a reçu le produit de l'admin
    assert stock(c_conn)[2] == 4  # lot B : 10 - 2 - 4
    assert max(stock(c_conn).values()) >= 4 and 40 in stock(c_conn).values()  # lot X1 reçu

    # Plages d'identifiants disjointes : les mouvements de l'admin sont dans SA plage,
    # ceux de la clinique dans la sienne, malgré les échanges.
    ids = {r[0] for r in c_conn.execute("SELECT id FROM stock_movements WHERE user_id = 1")}
    assert any(i > ID_RANGE_SIZE for i in ids) and any(i < ID_RANGE_SIZE for i in ids)
    CashService(c_conn).close_session(
        CTX, c_conn.execute("SELECT MAX(id) FROM cash_sessions").fetchone()[0], 0
    )
    own = insert_row(c_conn, "categories", {"nom": "Locale clinique"})
    assert own < ID_RANGE_SIZE


def test_new_ids_stay_in_own_range_even_after_receiving_the_other_stations_rows(clinic, admin):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, _ = admin
    c_engine.run_once()
    a_engine.run_once()
    admin_cat = insert_row(a_conn, "categories", {"nom": "Admin"})
    a_engine.run_once()
    c_engine.run_once()  # la clinique reçoit une catégorie d'id > 1 000 000 000
    assert (
        c_conn.execute("SELECT MAX(id) FROM categories").fetchone()[0] == admin_cat > ID_RANGE_SIZE
    )
    # Sans attribution explicite, SQLite aurait continué APRÈS 1 000 000 001 (collision future).
    clinic_cat = insert_row(c_conn, "categories", {"nom": "Clinique"})
    assert clinic_cat < ID_RANGE_SIZE
    # Même chose via le code de l'application (dépôts) : lot + mouvement de stock.
    before = {r[0] for r in c_conn.execute("SELECT id FROM stock_movements")}
    LotService(c_conn).receive_stock(
        CTX, product_id=1, supplier_id=1, numero_lot="NEW", date_peremption=FAR(100), quantite=5
    )
    created = {r[0] for r in c_conn.execute("SELECT id FROM stock_movements")} - before
    assert len(created) == 1 and max(created) < ID_RANGE_SIZE
    lot_id = c_conn.execute("SELECT id FROM lots WHERE numero_lot = 'NEW'").fetchone()[0]
    assert lot_id < ID_RANGE_SIZE


# --- coupures ---------------------------------------------------------------------------
def test_offline_work_is_kept_and_sent_when_connection_returns(clinic):
    conn, engine, transport = clinic
    transport.down = True
    with pytest.raises(SyncNetworkError):
        engine.run_once()
    pending = pending_count(conn)
    assert pending > 0
    conn.execute("INSERT INTO categories (nom) VALUES ('Hors ligne')")
    assert pending_count(conn) == pending + 1
    transport.down = False
    report = engine.run_once()
    assert report.pushed == pending + 1 and report.pending == 0
    assert report.push_rejected == 0


def test_cursor_does_not_advance_if_the_pull_fails_midway(clinic, admin):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, a_transport = admin
    c_engine.run_once()
    original_get = a_transport.get

    def flaky_get(path, params=None):
        page = original_get(path, params)
        if params and params["after"] > 0:
            raise SyncNetworkError("coupure au 2e paquet")
        return page

    a_transport.get = flaky_get
    a_engine._batch = 10  # plusieurs paquets
    with pytest.raises(SyncNetworkError):
        a_engine.pull()
    # Le premier paquet est appliqué ET son curseur enregistré ensemble : on reprend là.
    assert 0 < status(a_conn).last_pulled_seq
    a_transport.get = original_get
    a_engine.pull()
    assert_same_data(c_conn, a_conn)


# --- conflits conservés, jamais perdus ----------------------------------------------------
def test_conflicting_product_codes_are_recorded_on_both_sides(clinic, admin):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, _ = admin
    c_engine.run_once()
    a_engine.run_once()
    # Même code produit créé des deux côtés, hors ligne.
    c_conn.execute(
        "INSERT INTO products (code, nom_commercial, prix_vente) VALUES ('DUP', 'Clinique', 1)"
    )
    a_conn.execute(
        "INSERT INTO products (code, nom_commercial, prix_vente) VALUES ('DUP', 'Admin', 2)"
    )
    c_engine.run_once()  # la clinique passe en premier
    report = a_engine.run_once()  # l'admin est refusé à l'envoi ET ne peut pas appliquer l'autre
    assert report.push_rejected == 1 and report.apply_conflicts == 1
    kinds = sorted(r["kind"] for r in list_rejects(a_conn))
    assert kinds == ["APPLY", "PUSH"]
    push = next(r for r in list_rejects(a_conn) if r["kind"] == "PUSH")
    assert "DUP" in push["payload"] or "products" in push["table_name"]
    assert status(a_conn).open_rejects == 2
    # Le reste continue de fonctionner.
    a_conn.execute("INSERT INTO categories (nom) VALUES ('Après conflit')")
    a_engine.run_once()
    c_engine.run_once()
    assert (
        c_conn.execute("SELECT COUNT(*) FROM categories WHERE nom = 'Après conflit'").fetchone()[0]
        == 1
    )


def test_impossible_stock_movement_is_kept_aside_and_the_rest_still_applies(clinic, admin, srv):
    c_conn, c_engine, _ = clinic
    a_conn, a_engine, _ = admin
    c_engine.run_once()
    a_engine.run_once()
    # L'admin retire plus de stock que la clinique n'en a (la clinique avait vendu entre-temps).
    a_conn.execute(
        "INSERT INTO stock_movements (type, product_id, lot_id, quantite_signee, user_id, motif) "
        "VALUES ('CASSE', 1, 2, -8, 1, 'Casse')"
    )
    c_conn.execute(
        "INSERT INTO stock_movements (type, product_id, lot_id, quantite_signee, user_id, motif) "
        "VALUES ('CASSE', 1, 2, -8, 1, 'Autre casse')"
    )
    a_engine.run_once()
    report = c_engine.run_once()  # reçoit -8 alors qu'il ne reste plus rien sur le lot B
    assert report.apply_conflicts == 1
    rejected = list_rejects(c_conn)[0]
    assert rejected["kind"] == "APPLY" and rejected["table_name"] == "stock_movements"
    assert json.loads(rejected["payload"])["quantite_signee"] == -8  # rien n'est perdu
    assert c_conn.execute("SELECT quantite_disponible FROM lots WHERE id = 2").fetchone()[0] == 0


# --- transport HTTP réel ----------------------------------------------------------------
def test_plain_http_is_only_accepted_on_the_local_network():
    assert check_url("https://sync.exemple.cm/") == "https://sync.exemple.cm"
    for ok in (
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://192.168.1.20:8000",
        "http://10.0.0.5:8000",
        "http://172.16.0.9",
        "http://172.31.255.1",
        "http://[::1]:8000",
    ):
        assert check_url(ok)
    for bad in (
        "http://sync.exemple.cm",  # nom de domaine : https obligatoire
        "http://8.8.8.8",  # adresse publique
        "http://172.32.0.1",  # juste hors de 172.16.0.0/12
        "http://192.169.1.1",  # juste hors de 192.168.0.0/16
        "http://pc-clinique.local",  # nom, même local : pas d'IP littérale
        "ftp://192.168.1.2",
        "sync.exemple.cm",
        "",
    ):
        with pytest.raises(SyncServerError):
            check_url(bad)


@pytest.fixture
def live_server(srv):  # noqa: F811
    """Vrai serveur HTTP (uvicorn) sur un port libre, pour tester HttpTransport."""
    import socket
    import threading
    import time

    import uvicorn

    from sync_server.api import app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", srv.tokens
    server.should_exit = True
    thread.join(timeout=5)


def test_http_transport_end_to_end(live_server, clinic, admin):
    url, tokens = live_server
    c_conn, _, _ = clinic
    a_conn, _, _ = admin
    c_http = HttpTransport(url, tokens["clinique-1"])
    c_http.ping()
    SyncEngine(c_conn, c_http).run_once()
    a_http = HttpTransport(url, tokens["admin-1"])
    SyncEngine(a_conn, a_http).run_once()
    assert_same_data(c_conn, a_conn)
    with pytest.raises(SyncAuthError):
        HttpTransport(url, "mauvais-jeton").get("/v1/whoami")
    with pytest.raises(SyncNetworkError):
        HttpTransport("http://127.0.0.1:9", tokens["admin-1"], timeout=2).ping()
