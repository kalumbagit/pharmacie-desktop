-- Tables propres au serveur de synchronisation.

CREATE TABLE devices (
    id            BIGSERIAL PRIMARY KEY,
    code          TEXT NOT NULL UNIQUE,
    role          TEXT NOT NULL CHECK (role IN ('CLINIQUE', 'ADMIN')),
    token_hash    TEXT NOT NULL UNIQUE,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at  TIMESTAMPTZ
);

-- Journal central : tout changement reçu, dans l'ordre d'arrivée (server_seq).
-- (device_id, origin_seq) garantit l'idempotence : un paquet renvoyé n'est jamais rejoué.
CREATE TABLE change_log (
    server_seq   BIGSERIAL PRIMARY KEY,
    device_id    BIGINT NOT NULL REFERENCES devices (id),
    origin_seq   BIGINT NOT NULL,
    table_name   TEXT NOT NULL,
    row_id       BIGINT NOT NULL,
    op           TEXT NOT NULL CHECK (op IN ('I', 'U', 'D')),
    payload      JSONB NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('OK', 'REJECTED')),
    error        TEXT,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (device_id, origin_seq)
);

CREATE INDEX change_log_ok_idx ON change_log (server_seq) WHERE status = 'OK';
