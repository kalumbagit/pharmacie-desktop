"""Synchronisation côté interface : thread de fond, premier rattachement d'un poste admin."""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("pgserver")
pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.database import connect, migrate  # noqa: E402
from app.core.sync_client import HttpTransport, SyncEngine  # noqa: E402
from app.core.sync_state import enroll_device, list_rejects, status  # noqa: E402
from app.ui.auth_pages import LoginPage, SetupPage  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.sync_pages import SyncConnectPage, SyncPage, describe  # noqa: E402
from app.ui.sync_worker import (  # noqa: E402
    AUTH,
    CONFLICTS,
    OFFLINE,
    PENDING,
    SYNCED,
    SyncWorker,
)
from tests.test_sync_engine import clinic, live_server  # noqa: E402,F401
from tests.test_sync_server import pg, srv  # noqa: E402,F401


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def wait_until(app, condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def station(tmp_path, monkeypatch, qapp):
    """Un poste vierge avec une vraie base fichier et sa fenêtre principale."""
    monkeypatch.setenv("PHARMACIE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PHARMACIE_DOCUMENTS_DIR", str(tmp_path / "docs"))
    settings = Settings.load()
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    migrate(conn)
    window = MainWindow(settings, conn)
    yield window, conn, settings
    window.close()
    deadline = time.monotonic() + 5
    while window.sync_worker.is_running() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not window.sync_worker.is_running(), "le thread de synchronisation doit s'arrêter"
    conn.close()
    window.deleteLater()  # destruction ordonnée avant celle de QApplication
    qapp.processEvents()


def test_window_starts_and_stops_cleanly_without_a_server(station, qapp):
    window, conn, _ = station
    assert isinstance(window._page, SetupPage)
    wait_until(qapp, lambda: window.sync_state[0] == "disabled")
    assert window.sync_label is None or not window.sync_label.isVisible()
    labels = [b.text() for b in window._page.findChildren(QPushButton)]
    assert "Rattacher à un serveur existant" in labels


def test_new_admin_station_joins_the_server_and_can_log_in(station, qapp, live_server, clinic):  # noqa: F811
    url, tokens = live_server
    c_conn, c_engine, _ = clinic
    SyncEngine(c_conn, HttpTransport(url, tokens["clinique-1"])).run_once()  # la clinique publie

    window, conn, _ = station
    window.show_sync_connect(first_run=True)
    page = window._page
    assert isinstance(page, SyncConnectPage)
    page.url.setText(url)
    page.token.setText(tokens["admin-1"])
    page._submit()
    assert page.error.text() == ""

    # Le thread de fond reçoit les comptes ; l'écran de connexion apparaît tout seul.
    assert wait_until(qapp, lambda: isinstance(window._page, LoginPage)), page.error.text()
    st = status(conn)
    assert (st.enabled, st.role, st.device_code) == (True, "ADMIN", "admin-1")
    assert (
        conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        == c_conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    )
    assert conn.execute("SELECT COUNT(*) FROM lots").fetchone()[0] == 2
    assert not window.auth.needs_setup()
    assert window.sync_state[0] in (SYNCED, PENDING)


def test_bad_token_and_unreachable_server_are_reported_without_enrolling(
    station, qapp, live_server
):
    url, _tokens = live_server
    window, conn, _ = station
    window.show_sync_connect(first_run=True)
    page = window._page
    page.url.setText(url)
    page.token.setText("mauvais-jeton")
    page._submit()
    assert "Jeton" in page.error.text()
    assert (
        status(conn).enabled is False
    )  # rien n'est activé tant que le serveur ne reconnaît pas le jeton

    page.url.setText("http://127.0.0.1:9")
    page.token.setText("x")
    page._submit()
    assert "injoignable" in page.error.text().lower()
    assert status(conn).enabled is False

    page.url.setText("http://sync.exemple.cm")
    page._submit()
    assert "https" in page.error.text()


def test_worker_cycle_reports_each_state(tmp_path, qapp, live_server, clinic):  # noqa: F811
    """Un cycle sans thread : l'état signalé est le bon dans chaque situation."""
    url, tokens = live_server
    db = connect(tmp_path / "w.db")
    migrate(db)
    worker = SyncWorker(tmp_path / "w.db")
    seen: list[tuple[str, int]] = []
    worker.status_changed.connect(lambda state, pending, _d: seen.append((state, pending)))

    worker.run_cycle(db)
    assert seen[-1][0] == "disabled"

    enroll_device(db, "admin-1", "ADMIN")
    from app.core.sync_state import configure_server

    configure_server(db, "http://127.0.0.1:9", tokens["admin-1"])  # port fermé
    worker.run_cycle(db)
    assert seen[-1][0] == OFFLINE

    configure_server(db, url, "mauvais")
    worker.run_cycle(db)
    assert seen[-1][0] == AUTH

    configure_server(db, url, tokens["admin-1"])
    worker.run_cycle(db)
    assert seen[-1] == (SYNCED, 0)
    assert status(db).last_error is None and status(db).last_sync_at

    # Un changement refusé par le serveur : l'état passe à « à examiner ».
    db.execute("INSERT INTO products (code, nom_commercial, prix_vente) VALUES ('DUP', 'A', 1)")
    c_conn, _, _ = clinic
    c_conn.execute("INSERT INTO products (code, nom_commercial, prix_vente) VALUES ('DUP', 'B', 1)")
    SyncEngine(c_conn, HttpTransport(url, tokens["clinique-1"])).run_once()
    worker.run_cycle(db)
    assert seen[-1][0] == CONFLICTS and len(list_rejects(db)) == 2
    db.close()


def test_sync_page_lists_conflicts_and_status_text(station, qapp):
    window, conn, _ = station
    enroll_device(conn, "clinique-1", "CLINIQUE")
    conn.execute(
        "INSERT INTO sync_rejects (kind, ref_seq, table_name, row_id, op, payload, error) "
        "VALUES ('PUSH', 7, 'products', 3, 'I', '{}', 'doublon [products_code_key]')"
    )
    page = SyncPage(window)
    assert page.table.rowCount() == 1
    assert "doublon" in page.table.item(0, 3).text()
    page.table.selectRow(0)
    page._resolve_selected()  # marque comme examiné, recharge la page
    assert list_rejects(conn) == []
    assert describe(OFFLINE, 3) == "Hors ligne (3 en attente)"
    assert describe(SYNCED, 0) == "Synchronisé"
    # Cette page est créée hors de la fenêtre (sans parent) : on la détruit ici, sinon elle
    # survivrait à QApplication et ferait planter la fin du processus de test.
    page.deleteLater()
    qapp.processEvents()
