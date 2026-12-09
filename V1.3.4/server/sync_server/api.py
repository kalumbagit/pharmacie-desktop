"""API HTTP de synchronisation (FastAPI)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from sync_server import release, sync
from sync_server.db import connect
from sync_server.security import hash_token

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
    app_version: str | None = None  # version annoncée par le poste (en-tête X-App-Version)


def current_device(
    conn: Conn,
    authorization: Annotated[str | None, Header()] = None,
    x_app_version: Annotated[str | None, Header()] = None,
) -> Device:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Jeton manquant.", headers={"WWW-Authenticate": "Bearer"})
    token_hash = hash_token(authorization[7:].strip())
    app_version = (x_app_version or "").strip()[:40] or None
    row = conn.execute(
        "UPDATE devices SET last_seen_at = now(), app_version = COALESCE(%s, app_version) "
        "WHERE token_hash = %s AND active RETURNING id, code, role",
        (app_version, token_hash),
    ).fetchone()
    conn.commit()
    if row is None:
        raise HTTPException(401, "Jeton invalide ou poste révoqué.", headers={"WWW-Authenticate": "Bearer"})
    return Device(**row, app_version=app_version)


CurrentDevice = Annotated[Device, Depends(current_device)]


def up_to_date_device(device: CurrentDevice, conn: Conn) -> Device:
    """Poste autorisé à SYNCHRONISER : refus (HTTP 426) si une mise à jour est imposée et que ce
    poste est en retard. Un poste qui n'annonce aucune version est considéré comme très ancien."""
    policy = release.get_release(conn)
    if release.evaluate(policy, device.app_version) == "UPDATE_REQUIRED":
        raise HTTPException(
            426,
            detail={
                "code": "UPDATE_REQUIRED",
                "target_version": policy.target_version,
                "message": policy.message,
                "download_url": policy.download_url,
            },
        )
    return device


SyncDevice = Annotated[Device, Depends(up_to_date_device)]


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


@app.get("/v1/app/status")
def app_status(device: CurrentDevice, conn: Conn) -> dict[str, Any]:
    """Politique de mise à jour applicable à ce poste (sa version vient de X-App-Version)."""
    return release.as_response(release.get_release(conn), device.app_version)


@app.post("/v1/sync/push")
def push(request: PushRequest, device: SyncDevice, conn: Conn) -> dict[str, Any]:
    seqs = [c.seq for c in request.changes]
    if any(b <= a for a, b in zip(seqs, seqs[1:])):
        raise HTTPException(422, "Les changements doivent être envoyés par `seq` strictement croissant.")
    incoming = [
        sync.IncomingChange(c.seq, c.table, c.row_id, c.op, c.payload) for c in request.changes
    ]
    return sync.push(conn, device.id, incoming)


@app.get("/v1/sync/pull")
def pull(
    device: SyncDevice,
    conn: Conn,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_BATCH)] = MAX_BATCH,
) -> dict[str, Any]:
    return sync.pull(conn, device.id, after, limit)
