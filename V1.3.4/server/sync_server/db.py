from __future__ import annotations

import os

import psycopg
from psycopg.rows import dict_row


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("Variable d'environnement DATABASE_URL manquante.")
    return url


def connect() -> psycopg.Connection:
    """Connexion PostgreSQL (transaction explicite : à valider avec `conn.commit()`)."""
    return psycopg.connect(database_url(), row_factory=dict_row)
