-- Migration 0009 : politique de mise à jour reçue du serveur, mémorisée sur le poste.
--
-- Elle est conservée localement pour qu'un poste HORS LIGNE reste soumis à la dernière consigne
-- connue (sinon il suffirait de couper le réseau pour contourner une mise à jour obligatoire).
-- Ce n'est PAS une donnée synchronisée : chaque poste a la sienne.

ALTER TABLE sync_state
    ADD COLUMN update_status TEXT NOT NULL DEFAULT 'OK'
    CHECK (update_status IN ('OK', 'UPDATE_AVAILABLE', 'UPDATE_REQUIRED'));
ALTER TABLE sync_state ADD COLUMN update_target TEXT;
ALTER TABLE sync_state ADD COLUMN update_message TEXT NOT NULL DEFAULT '';
ALTER TABLE sync_state ADD COLUMN update_url TEXT NOT NULL DEFAULT '';
ALTER TABLE sync_state ADD COLUMN update_checked_at TEXT;
