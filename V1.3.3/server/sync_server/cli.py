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
from sync_server.security import hash_token, new_token


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sync_server.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db")
    create = sub.add_parser("create-device")
    create.add_argument("code")
    create.add_argument("role", choices=["CLINIQUE", "ADMIN"])
    sub.add_parser("list-devices")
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
                "SELECT code, role, active, created_at, last_seen_at FROM devices ORDER BY id"
            ):
                state = "actif" if row["active"] else "RÉVOQUÉ"
                print(f"{row['code']:20s} {row['role']:9s} {state:8s} vu: {row['last_seen_at']}")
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
