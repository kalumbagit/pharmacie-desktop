-- Migration 0006 : moteur de synchronisation côté poste.
--
-- * sync_state : adresse du serveur, jeton du poste, dernier résultat.
-- * sync_rejects : changements qui n'ont pas pu passer, dans un sens ou dans l'autre.
--     PUSH  = refusé par le serveur (ref_seq = n° du changement dans sync_outbox)
--     APPLY = reçu du serveur mais impossible à appliquer ici (ref_seq = server_seq)
--   Rien n'est perdu : le contenu complet est conservé pour être examiné.
-- * Deux triggers de validation d'état sont recréés avec une garde : quand le poste applique
--   des données REÇUES (applying = 1), la session de caisse n'est pas revérifiée (elle peut
--   être déjà clôturée ; la vente a été validée par le poste d'origine).

ALTER TABLE sync_state ADD COLUMN server_url   TEXT;
ALTER TABLE sync_state ADD COLUMN auth_token   TEXT;
ALTER TABLE sync_state ADD COLUMN last_sync_at TEXT;
ALTER TABLE sync_state ADD COLUMN last_error   TEXT;

CREATE TABLE sync_rejects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('PUSH', 'APPLY')),
    ref_seq     INTEGER NOT NULL,
    table_name  TEXT NOT NULL,
    row_id      INTEGER NOT NULL,
    op          TEXT NOT NULL,
    payload     TEXT NOT NULL,
    error       TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    resolved_at TEXT
);

CREATE INDEX idx_sync_rejects_open ON sync_rejects (id) WHERE resolved_at IS NULL;

DROP TRIGGER payments_session_open;
CREATE TRIGGER payments_session_open
BEFORE INSERT ON payments
WHEN (SELECT applying FROM sync_state WHERE id = 1) = 0
 AND (
    SELECT statut
    FROM cash_sessions
    WHERE id = NEW.cash_session_id
 ) != 'OUVERTE'
BEGIN
    SELECT RAISE(ABORT, 'La session de caisse est clôturée');
END;

DROP TRIGGER sales_session_open;
CREATE TRIGGER sales_session_open
BEFORE INSERT ON sales
WHEN (SELECT applying FROM sync_state WHERE id = 1) = 0
 AND (
    SELECT statut
    FROM cash_sessions
    WHERE id = NEW.cash_session_id
 ) != 'OUVERTE'
BEGIN
    SELECT RAISE(ABORT, 'La session de caisse est clôturée');
END;
