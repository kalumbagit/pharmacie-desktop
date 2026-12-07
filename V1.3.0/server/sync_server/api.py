"""API HTTP de synchronisation (FastAPI)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any, Literal

import hmac
import os

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from sync_server import sync
from sync_server.db import connect
from sync_server.security import hash_token
from sync_server.migrate import init_db

MAX_BATCH = 500

app = FastAPI(title="Pharmacie : serveur de synchronisation", version="0.1.0")


def get_conn() -> Iterator[psycopg.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


class Device(BaseModel):
    id: int
    code: str
    role: str


def current_device(conn: Conn, authorization: Annotated[str | None, Header()] = None) -> Device:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Jeton manquant.", headers={"WWW-Authenticate": "Bearer"})
    token_hash = hash_token(authorization[7:].strip())
    row = conn.execute(
        "UPDATE devices SET last_seen_at = now() WHERE token_hash = %s AND active "
        "RETURNING id, code, role",
        (token_hash,),
    ).fetchone()
    conn.commit()
    if row is None:
        raise HTTPException(401, "Jeton invalide ou poste révoqué.", headers={"WWW-Authenticate": "Bearer"})
    return Device(**row)


CurrentDevice = Annotated[Device, Depends(current_device)]


class ChangeIn(BaseModel):
    seq: int = Field(ge=1)
    table: str = Field(min_length=1, max_length=64)
    row_id: int
    op: Literal["I", "U", "D"]
    payload: dict[str, Any]


class PushRequest(BaseModel):
    changes: list[ChangeIn] = Field(max_length=MAX_BATCH)


@app.get("/health")
def health(conn: Conn) -> dict[str, str]:
    conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/v1/whoami")
def whoami(device: CurrentDevice) -> Device:
    return device


@app.post("/v1/sync/push")
def push(request: PushRequest, device: CurrentDevice, conn: Conn) -> dict[str, Any]:
    seqs = [c.seq for c in request.changes]
    if any(b <= a for a, b in zip(seqs, seqs[1:])):
        raise HTTPException(422, "Les changements doivent être envoyés par `seq` strictement croissant.")
    incoming = [
        sync.IncomingChange(c.seq, c.table, c.row_id, c.op, c.payload) for c in request.changes
    ]
    return sync.push(conn, device.id, incoming)


@app.get("/v1/sync/pull")
def pull(
    device: CurrentDevice,
    conn: Conn,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_BATCH)] = MAX_BATCH,
) -> dict[str, Any]:
    return sync.pull(conn, device.id, after, limit)

@app.post("/admin/migrations")
def apply_migrations(
    conn: Conn,
    migration_token: Annotated[str | None, Header(alias="X-Migration-Token")] = None,
) -> dict[str, Any]:

    # Token obligatoire pour protéger la route
    expected_token = os.getenv("MIGRATION_TOKEN")

    if not expected_token:
        raise HTTPException(
            status_code=503,
            detail="MIGRATION_TOKEN n'est pas configuré sur le serveur.",
        )

    # Vérification du token
    if not migration_token or not hmac.compare_digest(
        migration_token,
        expected_token,
    ):
        raise HTTPException(
            status_code=403,
            detail="Token de migration invalide.",
        )

    # Application des migrations
    applied = init_db(conn)

    return {
        "status": "ok",
        "message": "Migrations exécutées avec succès.",
        "applied": applied,
        "count": len(applied),
    }