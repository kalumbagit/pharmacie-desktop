"""Fermeture et délais : un serveur figé ne doit jamais bloquer ni faire planter l'application."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

ROOT = Path(__file__).resolve().parents[1]

# Programme lancé dans un vrai processus : un serveur qui répond au test de connexion puis se
# fige ; la fenêtre est fermée pendant que la synchronisation attend ce serveur.
STALLED_SERVER_PROGRAM = textwrap.dedent(
    """
    import os, sys, tempfile, time, socket, threading
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    d = tempfile.mkdtemp()
    os.environ["PHARMACIE_DATA_DIR"] = d + "/data"
    os.environ["PHARMACIE_DOCUMENTS_DIR"] = d + "/docs"
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(50)
    port = srv.getsockname()[1]
    held = []
    def serve():
        while True:
            c, _ = srv.accept(); held.append(c)
            if b"GET /health" in c.recv(4096):
                c.sendall(b"HTTP/1.1 200 OK\\r\\nContent-Type: application/json\\r\\n"
                          b"Content-Length: 15\\r\\nConnection: close\\r\\n\\r\\n" + b'{"status":"ok"}')
                c.close()
    threading.Thread(target=serve, daemon=True).start()
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QTimer
    from app.core.config import Settings
    from app.core.database import connect, migrate
    from app.core.sync_state import configure_server, enroll_device
    from app.ui.main_window import MainWindow
    settings = Settings.load(); settings.ensure_dirs()
    conn = connect(settings.db_path); migrate(conn)
    enroll_device(conn, "clinique-1", "CLINIQUE")
    configure_server(conn, f"http://127.0.0.1:{port}", "jeton")
    app = QApplication(sys.argv)
    window = MainWindow(settings, conn); window.show()
    def close_now():
        started = time.monotonic(); window.close()
        print(f"CLOSE_SECONDS={time.monotonic() - started:.2f}", flush=True)
    QTimer.singleShot(2500, close_now)   # le cycle attend déjà la réponse du serveur
    code = app.exec(); conn.close(); sys.exit(code)
    """
)


def test_closing_while_the_server_is_stalled_is_fast_and_does_not_crash():
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", STALLED_SERVER_PROGRAM],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = result.stdout + result.stderr
    assert "Destroyed while thread" not in output, output
    assert result.returncode == 0, output  # avant : 134 (abort) après 5 s de gel
    close_seconds = float(
        next(line for line in output.splitlines() if line.startswith("CLOSE_SECONDS=")).split("=")[1]
    )
    assert close_seconds < 2.5  # fermeture : 1 s d'attente au plus, jamais l'appel réseau
    assert time.monotonic() - started < 20


def test_connecting_to_an_unresponsive_server_does_not_freeze_the_window_for_long(
    tmp_path, monkeypatch
):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from app.core.config import Settings
    from app.core.database import connect, migrate
    from app.core.sync_state import status
    from app.ui.main_window import MainWindow

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(10)
    held = []
    threading.Thread(
        target=lambda: [held.append(server.accept()) for _ in iter(int, 1)], daemon=True
    ).start()

    monkeypatch.setenv("PHARMACIE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PHARMACIE_DOCUMENTS_DIR", str(tmp_path / "docs"))
    app = QApplication.instance() or QApplication([])
    settings = Settings.load()
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    migrate(conn)
    window = MainWindow(settings, conn)
    window.show_sync_connect(first_run=True)
    page = window._page
    page.url.setText(f"http://127.0.0.1:{server.getsockname()[1]}")
    page.token.setText("jeton")
    started = time.monotonic()
    page._submit()
    assert time.monotonic() - started < 10  # avant : 20 s de fenêtre figée
    assert "injoignable" in page.error.text().lower()
    assert status(conn).enabled is False  # rien n'est activé tant que le serveur n'a pas répondu
    window.close()
    window.deleteLater()
    app.processEvents()
    server.close()
