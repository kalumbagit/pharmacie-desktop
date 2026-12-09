"""Poste : mise à jour imposée par le serveur (OK / disponible / obligatoire)."""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("pgserver")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from app.core.database import connect, migrate  # noqa: E402
from app.core.sync_client import (  # noqa: E402
    HttpTransport,
    SyncServerError,
    SyncUpgradeRequired,
)
from app.core.sync_state import configure_server, enroll_device  # noqa: E402
from app.core.update_policy import (  # noqa: E402
    AVAILABLE,
    OK,
    REQUIRED,
    UpdatePolicy,
    from_server,
    load_policy,
    save_policy,
)
from app.core.version import APP_VERSION, is_older, parse_version  # noqa: E402
from app.ui.auth_pages import LoginPage, SetupPage  # noqa: E402
from app.ui.cash_pages import CashPage, SaleDonePage  # noqa: E402
from app.ui.sync_worker import SYNCED, UPGRADE, SyncWorker  # noqa: E402
from app.ui.update_pages import UpdateRequiredPage  # noqa: E402
from tests.test_actes_ui import qapp, window  # noqa: E402,F401
from tests.test_sync_engine import live_server  # noqa: E402,F401
from tests.test_sync_server import pg, server_db, srv  # noqa: E402,F401
from tests.test_update_policy_server import set_policy  # noqa: E402


def wait_until(app, condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


def attach(conn, url, token):
    enroll_device(conn, "clinique-1", "CLINIQUE")
    configure_server(conn, url, token)


# --- versions et politique --------------------------------------------------------------
def test_version_helpers_and_the_current_version():
    assert parse_version(APP_VERSION) > (0, 0, 0, 0)
    assert is_older("1.3.0", "1.4.0") and not is_older("1.4.0", "1.4.0")


def test_effective_status_uses_the_installed_version():
    required = UpdatePolicy(REQUIRED, "9.9.9", "Obligatoire")
    assert required.effective_status("1.0.0") == REQUIRED
    assert required.effective_status("9.9.9") == OK  # déjà à jour : plus concerné
    assert UpdatePolicy(AVAILABLE, "9.9.9").effective_status("1.0.0") == AVAILABLE
    assert UpdatePolicy().effective_status("1.0.0") == OK


def test_a_malformed_server_answer_never_blocks_the_users():
    for garbage in ({}, {"status": "N_IMPORTE_QUOI"}, {"status": None}, {"status": 3}):
        assert from_server(garbage).effective_status("0.0.1") == OK
    parsed = from_server(
        {"status": "UPDATE_REQUIRED", "target_version": "2.0.0", "message": "m" * 500}
    )
    assert parsed.status == REQUIRED and len(parsed.message) == 300


def test_the_policy_survives_a_restart(tmp_path):
    conn = connect(tmp_path / "p.db")
    migrate(conn)
    assert load_policy(conn) == UpdatePolicy()
    save_policy(conn, UpdatePolicy(REQUIRED, "1.9.0", "Correctif de sécurité", "https://x.cm/u"))
    reopened = connect(tmp_path / "p.db")
    assert load_policy(reopened) == UpdatePolicy(
        REQUIRED, "1.9.0", "Correctif de sécurité", "https://x.cm/u"
    )


# --- transport --------------------------------------------------------------------------
def test_transport_announces_its_version_and_maps_http_426(live_server):  # noqa: F811
    url, tokens = live_server
    transport = HttpTransport(url, tokens["clinique-1"])
    assert from_server(transport.app_status()).status == OK
    assert (
        server_db.connect()
        .execute("SELECT app_version FROM devices WHERE code = 'clinique-1'")
        .fetchone()["app_version"]
        == APP_VERSION
    )

    set_policy(
        "UPDATE_REQUIRED", "99.0.0", "Correctif de sécurité obligatoire.", "https://exemple.cm/v99"
    )
    with pytest.raises(SyncUpgradeRequired) as refused:
        transport.get("/v1/sync/pull", {"after": 0, "limit": 10})
    assert refused.value.target_version == "99.0.0"
    assert refused.value.download_url == "https://exemple.cm/v99"
    assert "sécurité" in str(refused.value)
    assert (
        from_server(transport.app_status()).status == REQUIRED
    )  # le poste peut toujours demander pourquoi


# --- thread de synchronisation ------------------------------------------------------------
def make_worker(tmp_path, url, token):
    conn = connect(tmp_path / "w.db")
    migrate(conn)
    attach(conn, url, token)
    worker = SyncWorker(tmp_path / "w.db")
    seen = {"policy": [], "state": []}
    worker.update_policy_changed.connect(lambda *args: seen["policy"].append(args))
    worker.status_changed.connect(lambda state, pending, detail: seen["state"].append(state))
    return conn, worker, seen


def test_worker_reports_each_policy_and_throttles_the_checks(tmp_path, qapp, live_server):  # noqa: F811
    url, tokens = live_server
    conn, worker, seen = make_worker(tmp_path, url, tokens["clinique-1"])

    worker.run_cycle(conn)
    assert seen["policy"] == [("OK", "", "", "")] and seen["state"][-1] == SYNCED
    worker.run_cycle(conn)
    assert len(seen["policy"]) == 1  # pas de nouvelle demande avant 5 minutes

    set_policy("UPDATE_AVAILABLE", "99.0.0", "Nouvelle version.", "https://exemple.cm/v99")
    worker.check_policy_now()
    worker.run_cycle(conn)
    assert seen["policy"][-1] == (
        "UPDATE_AVAILABLE",
        "99.0.0",
        "Nouvelle version.",
        "https://exemple.cm/v99",
    )
    assert seen["state"][-1] == SYNCED  # une simple alerte ne gêne pas la synchronisation
    assert load_policy(conn).status == AVAILABLE  # mémorisée

    set_policy("OK")
    worker.check_policy_now()
    worker.run_cycle(conn)
    assert seen["policy"][-1][0] == "OK" and load_policy(conn).status == OK


def test_worker_stops_syncing_and_remembers_a_required_update(tmp_path, qapp, live_server):  # noqa: F811
    url, tokens = live_server
    conn, worker, seen = make_worker(tmp_path, url, tokens["clinique-1"])
    set_policy("UPDATE_REQUIRED", "99.0.0", "Correctif de sécurité.", "https://exemple.cm/v99")
    worker.run_cycle(conn)
    assert seen["policy"][-1][:2] == ("UPDATE_REQUIRED", "99.0.0")
    assert seen["state"][-1] == UPGRADE
    stored = load_policy(conn)
    assert stored.status == REQUIRED and stored.effective_status() == REQUIRED


def test_an_old_server_without_the_route_does_not_break_the_synchronisation(
    tmp_path,
    qapp,
    live_server,
    monkeypatch,  # noqa: F811
):
    url, tokens = live_server
    conn, worker, seen = make_worker(tmp_path, url, tokens["clinique-1"])

    def missing_route(self):
        raise SyncServerError("Erreur du serveur (HTTP 404).")

    monkeypatch.setattr(HttpTransport, "app_status", missing_route)
    worker.run_cycle(conn)
    assert seen["state"][-1] == SYNCED and seen["policy"] == []


# --- fenêtre principale -----------------------------------------------------------------
def test_required_update_blocks_every_screen_and_is_lifted_cleanly(window, qapp):  # noqa: F811
    window.show_home()
    window._on_update_policy(REQUIRED, "99.0.0", "Correctif de sécurité.", "https://exemple.cm/v99")
    assert isinstance(window._page, UpdateRequiredPage) and window.sidebar.isHidden()
    for go in (
        window.show_home,
        window.show_products,
        window.show_cash,
        window.show_services,
        window.show_login,
    ):
        go()
        assert isinstance(window._page, UpdateRequiredPage), go.__name__

    # La consigne est levée côté serveur : l'application revient à la normale, sans redémarrage.
    window._on_update_policy(OK, "", "", "")
    assert isinstance(window._page, (LoginPage, SetupPage))
    window.show_home()
    assert not isinstance(window._page, UpdateRequiredPage)


def test_an_up_to_date_station_is_never_blocked(window):  # noqa: F811
    window._on_update_policy(REQUIRED, "1.0.0", "Ancienne consigne encore affichée.", "")
    assert not window.update_required  # version installée >= version visée
    window.show_home()
    assert not isinstance(window._page, UpdateRequiredPage)


def test_a_sale_in_progress_is_never_cut_but_the_next_screen_is_blocked(window, qapp, monkeypatch):  # noqa: F811
    from app.services.actes import ServiceInput

    consult = window.service_catalog.create_service(
        window.ctx, ServiceInput("Consultation", "CONSULTATION", 3000)
    )
    window.cash.open_session(window.ctx, 0)
    window.show_cash()
    page = window._page
    assert isinstance(page, CashPage)
    page.act_picker.setCurrentText(next(k for k, s in page._services.items() if s.id == consult.id))
    page._add_act()
    assert page.has_pending_work()

    window._on_update_policy(REQUIRED, "99.0.0", "Obligatoire.", "")
    assert window._page is page  # le panier est intact : on n'interrompt pas l'encaissement

    page.pay_amount.setValue(page._quote.net)
    page._validate()
    assert isinstance(window._page, SaleDonePage)  # le reçu reste accessible
    window.show_cash()  # « nouvelle vente » : c'est ici que le blocage s'applique
    assert isinstance(window._page, UpdateRequiredPage)


def test_available_update_shows_a_banner_and_one_notice_per_session(window, monkeypatch):  # noqa: F811
    shown = []
    monkeypatch.setattr(
        QMessageBox, "information", staticmethod(lambda *args, **kw: shown.append(args[2]))
    )
    window._enter_app()
    assert window.update_label.isHidden()  # rien à signaler : aucun message

    window._on_update_policy(AVAILABLE, "99.0.0", "Meilleur suivi des stocks.", "")
    assert not window.update_label.isHidden() and "99.0.0" in window.update_label.text()
    assert len(shown) == 1 and "Meilleur suivi" in shown[0] and APP_VERSION in shown[0]
    window._on_update_policy(AVAILABLE, "99.0.0", "Meilleur suivi des stocks.", "")
    assert len(shown) == 1  # une seule fenêtre par session
    assert not isinstance(window._page, UpdateRequiredPage)  # alerte seulement, rien de bloqué

    window._on_update_policy(OK, "", "", "")
    assert window.update_label.isHidden()


def test_the_required_update_applies_at_startup_even_offline(tmp_path, monkeypatch, qapp):
    """Couper le réseau ne permet pas de contourner une mise à jour obligatoire."""
    from app.core.config import Settings
    from app.ui.main_window import MainWindow

    monkeypatch.setenv("PHARMACIE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PHARMACIE_DOCUMENTS_DIR", str(tmp_path / "docs"))
    settings = Settings.load()
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    migrate(conn)
    attach(conn, "http://127.0.0.1:9", "jeton")  # serveur injoignable
    save_policy(conn, UpdatePolicy(REQUIRED, "99.0.0", "Obligatoire.", ""))
    win = MainWindow(settings, conn)
    try:
        assert isinstance(win._page, UpdateRequiredPage)
        win.show_login()
        assert isinstance(win._page, UpdateRequiredPage)
    finally:
        win.close()
        deadline = time.monotonic() + 3
        while win.sync_worker.is_running() and time.monotonic() < deadline:
            time.sleep(0.02)
        conn.close()
        win.deleteLater()
        qapp.processEvents()


def test_end_to_end_the_developer_flips_the_switch_on_the_server(window, qapp, live_server):  # noqa: F811
    """Le scénario complet : la commande vient du serveur, l'application obéit puis se débloque."""
    url, tokens = live_server
    attach(window.conn, url, tokens["clinique-1"])
    window.request_sync()
    assert wait_until(qapp, lambda: window.sync_state[0] == SYNCED)
    assert not isinstance(window._page, UpdateRequiredPage)

    set_policy(
        "UPDATE_REQUIRED", "99.0.0", "Correctif de sécurité obligatoire.", "https://exemple.cm/v99"
    )
    window.request_policy_check()
    assert wait_until(qapp, lambda: isinstance(window._page, UpdateRequiredPage))
    assert load_policy(window.conn).status == REQUIRED

    set_policy("OK")
    window._page._recheck()
    assert wait_until(qapp, lambda: not isinstance(window._page, UpdateRequiredPage))
    assert not window.update_required
