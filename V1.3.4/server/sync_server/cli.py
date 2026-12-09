"""Administration du serveur.

    python -m sync_server.cli init-db
    python -m sync_server.cli create-device clinique-1 CLINIQUE
    python -m sync_server.cli create-device admin-1 ADMIN
    python -m sync_server.cli list-devices
    python -m sync_server.cli revoke-device clinique-1
"""

from __future__ import annotations

import argparse
import sys

from sync_server.db import connect
from sync_server.migrate import init_db
from sync_server.release import ReleaseError, get_release, set_release
from sync_server.security import hash_token, new_token
from sync_server.versions import is_older


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sync_server.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db")
    create = sub.add_parser("create-device")
    create.add_argument("code")
    create.add_argument("role", choices=["CLINIQUE", "ADMIN"])
    sub.add_parser("list-devices")
    sub.add_parser("release-status")
    setter = sub.add_parser("set-release")
    setter.add_argument("status", choices=["OK", "UPDATE_AVAILABLE", "UPDATE_REQUIRED"])
    setter.add_argument("--version", help="version visée, ex. 1.4.0 (obligatoire sauf pour OK)")
    setter.add_argument("--message", default="", help="texte affiché aux utilisateurs")
    setter.add_argument("--url", default="", help="adresse de téléchargement de la mise à jour")
    revoke = sub.add_parser("revoke-device")
    revoke.add_argument("code")
    args = parser.parse_args(argv)

    with connect() as conn:
        if args.command == "init-db":
            applied = init_db(conn)
            print("Schéma à jour." + (f" Appliqué : {', '.join(applied)}" if applied else ""))
        elif args.command == "create-device":
            token = new_token()
            conn.execute(
                "INSERT INTO devices (code, role, token_hash) VALUES (%s, %s, %s)",
                (args.code, args.role, hash_token(token)),
            )
            conn.commit()
            print(f"Poste « {args.code} » ({args.role}) créé.")
            print(f"JETON (à copier maintenant, il ne sera plus affichable) : {token}")
        elif args.command == "list-devices":
            for row in conn.execute(
                "SELECT code, role, active, created_at, last_seen_at, app_version "
                "FROM devices ORDER BY id"
            ):
                state = "actif" if row["active"] else "RÉVOQUÉ"
                version = row["app_version"] or "?"
                print(
                    f"{row['code']:20s} {row['role']:9s} {state:8s} v{version:8s} "
                    f"vu: {row['last_seen_at']}"
                )
        elif args.command == "release-status":
            current = get_release(conn)
            print(f"Politique : {current.status}  (version visée : {current.target_version or '-'})")
            if current.message:
                print(f"Message   : {current.message}")
            if current.download_url:
                print(f"Adresse   : {current.download_url}")
            late = [
                r for r in conn.execute("SELECT code, app_version FROM devices WHERE active ORDER BY id")
                if current.target_version and is_older(r["app_version"], current.target_version)
            ]
            for r in late:
                print(f"  en retard : {r['code']} (version {r['app_version'] or 'inconnue'})")
        elif args.command == "set-release":
            try:
                new = set_release(
                    conn, args.status, args.version, args.message, args.url, changed_by="cli"
                )
            except ReleaseError as exc:
                print(f"Refusé : {exc}")
                return 1
            print(f"Politique enregistrée : {new.status} (version visée : {new.target_version or '-'})")
        elif args.command == "revoke-device":
            n = conn.execute(
                "UPDATE devices SET active = FALSE WHERE code = %s", (args.code,)
            ).rowcount
            conn.commit()
            print("Poste révoqué." if n else "Poste introuvable.")
            return 0 if n else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
