-- Politique de mise à jour des postes : le serveur indique si l'application doit être mise à jour.
--
-- app_release : UNE seule ligne, modifiée par l'équipe de développement (voir cli set-release).
--   OK                 tout est à jour, aucun message.
--   UPDATE_AVAILABLE   une mise à jour est disponible : les postes en retard affichent une alerte.
--   UPDATE_REQUIRED    mise à jour nécessaire (correctif de sécurité...) : les postes en retard
--                      sont bloqués et le serveur refuse leur synchronisation (HTTP 426).
-- `target_version` est la version que les postes doivent avoir : un poste déjà à jour (ou plus
-- récent) est considéré OK même si le statut reste UPDATE_REQUIRED.
-- app_release_history : trace de chaque changement de politique.
-- devices.app_version : dernière version annoncée par chaque poste (pour savoir qui est en retard).

CREATE TABLE app_release (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    status          TEXT NOT NULL DEFAULT 'OK'
                    CHECK (status IN ('OK', 'UPDATE_AVAILABLE', 'UPDATE_REQUIRED')),
    target_version  TEXT,
    message         TEXT NOT NULL DEFAULT '',
    download_url    TEXT NOT NULL DEFAULT '',
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by      TEXT,
    CHECK (status = 'OK' OR target_version IS NOT NULL)
);

INSERT INTO app_release (id) VALUES (1);

CREATE TABLE app_release_history (
    id              BIGSERIAL PRIMARY KEY,
    status          TEXT NOT NULL,
    target_version  TEXT,
    message         TEXT NOT NULL DEFAULT '',
    download_url    TEXT NOT NULL DEFAULT '',
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    changed_by      TEXT
);

ALTER TABLE devices ADD COLUMN app_version TEXT;
