"""Serveur : politique de mise à jour (OK / mise à jour disponible / mise à jour nécessaire)."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("pgserver")

from sync_server import cli, release  # noqa: E402
from sync_server.versions import is_older, parse_version  # noqa: E402

from tests.test_sync_server import auth, pg, server_db, sql, srv  # noqa: E402,F401


def headers(client, version, code="clinique-1"):
    h = auth(client, code)
    if version is not None:
        h["X-App-Version"] = version
    return h


def set_policy(status, version=None, message="", url=""):
    with server_db.connect() as conn:
        return release.set_release(conn, status, version, message, url, changed_by="test")


def status_of(client, version, code="clinique-1"):
    r = client.get("/v1/app/status", headers=headers(client, version, code))
    assert r.status_code == 200, r.text
    return r.json()


# --- versions ---------------------------------------------------------------------------
def test_version_comparison():
    assert parse_version("1.4.0") == (1, 4, 0, 0) == parse_version("v1.4")
    assert parse_version(None) == parse_version("n'importe quoi") == (0, 0, 0, 0)
    assert is_older("1.3.9", "1.4.0") and is_older("1.9", "1.10") and is_older(None, "0.0.1")
    assert not is_older("1.4.0", "1.4") and not is_older("2.0", "1.99.99")


# --- les trois états --------------------------------------------------------------------
def test_ok_by_default_and_the_station_version_is_recorded(srv):
    assert status_of(srv, "1.3.0") == {
        "status": "OK",
        "target_version": None,
        "message": "",
        "download_url": "",
    }
    versions = {r["code"]: r["app_version"] for r in sql("SELECT code, app_version FROM devices")}
    assert versions == {"clinique-1": "1.3.0", "admin-1": None}


def test_update_available_alerts_only_stations_that_are_late(srv):
    set_policy(
        "UPDATE_AVAILABLE",
        "1.5.0",
        "Nouvelle version : meilleur suivi des stocks.",
        "https://exemple.cm/v1.5.0",
    )
    late = status_of(srv, "1.4.0")
    assert late["status"] == "UPDATE_AVAILABLE" and late["target_version"] == "1.5.0"
    assert late["message"].startswith("Nouvelle version") and late["download_url"].endswith(
        "v1.5.0"
    )
    assert status_of(srv, "1.5.0")["status"] == "OK"  # déjà à jour : aucun message
    assert status_of(srv, "1.6.2")["status"] == "OK"  # plus récent : idem
    # Une simple alerte ne bloque RIEN : la synchronisation continue.
    assert srv.get("/v1/sync/pull", headers=headers(srv, "1.4.0")).status_code == 200


def test_update_required_blocks_the_synchronisation_of_late_stations(srv):
    set_policy(
        "UPDATE_REQUIRED",
        "1.5.0",
        "Correctif de sécurité obligatoire.",
        "https://exemple.cm/v1.5.0",
    )
    late = headers(srv, "1.4.0")
    for call in (
        lambda: srv.get("/v1/sync/pull", headers=late),
        lambda: srv.post("/v1/sync/push", json={"changes": []}, headers=late),
    ):
        response = call()
        assert response.status_code == 426
        detail = response.json()["detail"]
        assert detail["code"] == "UPDATE_REQUIRED" and detail["target_version"] == "1.5.0"
        assert "sécurité" in detail["message"]
    # Le poste en retard peut toujours savoir POURQUOI (sinon il ne pourrait rien afficher).
    assert srv.get("/v1/whoami", headers=late).status_code == 200
    assert status_of(srv, "1.4.0")["status"] == "UPDATE_REQUIRED"
    # Un poste à jour continue de travailler normalement.
    ok = headers(srv, "1.5.0")
    assert srv.get("/v1/sync/pull", headers=ok).status_code == 200
    assert srv.post("/v1/sync/push", json={"changes": []}, headers=ok).status_code == 200


def test_a_station_that_announces_no_version_counts_as_very_old(srv):
    set_policy("UPDATE_REQUIRED", "1.5.0", "Obligatoire.")
    assert srv.get("/v1/sync/pull", headers=headers(srv, None)).status_code == 426


def test_lifting_the_requirement_unblocks_everyone_at_once(srv):
    set_policy("UPDATE_REQUIRED", "1.5.0")
    assert srv.get("/v1/sync/pull", headers=headers(srv, "1.4.0")).status_code == 426
    set_policy("OK")
    assert srv.get("/v1/sync/pull", headers=headers(srv, "1.4.0")).status_code == 200
    assert status_of(srv, "1.4.0")["status"] == "OK"


# --- sécurité de la table ---------------------------------------------------------------
def test_a_station_can_never_write_the_release_policy(srv):
    """La table fait partie du serveur, pas des tables synchronisées : sinon un poste pourrait
    s'auto-déclarer à jour ou bloquer tous les autres."""
    attempt = {
        "seq": 1,
        "table": "app_release",
        "row_id": 1,
        "op": "U",
        "payload": {"id": 1, "status": "OK", "target_version": None},
    }
    r = srv.post("/v1/sync/push", json={"changes": [attempt]}, headers=headers(srv, "1.5.0"))
    assert r.status_code == 200 and [x["seq"] for x in r.json()["rejected"]] == [1]
    assert "Table inconnue" in r.json()["rejected"][0]["error"]
    set_policy("UPDATE_REQUIRED", "9.0.0")
    assert release.get_release(server_db.connect()).status == "UPDATE_REQUIRED"


def test_the_policy_requires_a_device_token(srv):
    assert srv.get("/v1/app/status").status_code == 401


# --- administration ---------------------------------------------------------------------
def test_set_release_validates_and_keeps_a_history(srv):
    for bad in (
        ("UPDATE_REQUIRED", None),  # version visée obligatoire
        ("UPDATE_REQUIRED", "pas-une-version"),
        ("N_IMPORTE_QUOI", "1.5.0"),
    ):
        with pytest.raises(release.ReleaseError):
            set_policy(*bad)
    with pytest.raises(release.ReleaseError, match="300"):
        set_policy("UPDATE_AVAILABLE", "1.5.0", "x" * 301)
    with pytest.raises(release.ReleaseError, match="https"):
        set_policy("UPDATE_AVAILABLE", "1.5.0", "ok", "ftp://exemple.cm/x")
    set_policy("UPDATE_AVAILABLE", "1.5.0", "  texte   avec  espaces ")
    set_policy("UPDATE_REQUIRED", "1.5.0", "urgent")
    assert set_policy("OK").target_version is None  # « OK » efface la version visée
    history = [
        (r["status"], r["changed_by"])
        for r in sql("SELECT status, changed_by FROM app_release_history ORDER BY id")
    ]
    assert history == [("UPDATE_AVAILABLE", "test"), ("UPDATE_REQUIRED", "test"), ("OK", "test")]
    assert (
        sql("SELECT message FROM app_release_history ORDER BY id")[0]["message"]
        == "texte avec espaces"
    )


def test_cli_shows_who_is_late(srv, capsys, monkeypatch):
    status_of(srv, "1.3.0")
    set_policy("UPDATE_REQUIRED", "1.5.0", "Obligatoire")
    cli.main(["release-status"])
    out = capsys.readouterr().out
    assert "UPDATE_REQUIRED" in out and "1.5.0" in out and "en retard : clinique-1" in out
    assert "en retard : admin-1" in out  # n'a jamais annoncé de version
    assert cli.main(["set-release", "UPDATE_REQUIRED"]) == 1  # refusé : version manquante
    assert "Refusé" in capsys.readouterr().out
    assert cli.main(["set-release", "OK"]) == 0
    cli.main(["list-devices"])
    assert "v1.3.0" in capsys.readouterr().out
