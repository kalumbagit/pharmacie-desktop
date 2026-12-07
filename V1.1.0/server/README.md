# Serveur de synchronisation : Pharmacie

PostgreSQL + API FastAPI (HTTPS via Caddy). Le serveur est le **point central** : la clinique et
l'admin gardent chacun leur base SQLite locale et s'échangent leurs changements par ce serveur.

## Déploiement (VPS Linux avec Docker)

1. Pointez un nom de domaine vers l'IP du serveur (enregistrement DNS `A`), ports 80 et 443 ouverts.
2. Copiez le dossier `server/` sur le VPS, puis :
   ```bash
   cp .env.example .env        # renseigner POSTGRES_PASSWORD et DOMAIN
   docker compose up -d --build
   ```
3. Vérifiez : `https://<votre-domaine>/health` doit répondre `{"status":"ok"}`.
4. Créez un jeton par poste (affiché UNE seule fois, à coller dans l'application du poste) :
   ```bash
   docker compose exec api python -m sync_server.cli create-device clinique-1 CLINIQUE
   docker compose exec api python -m sync_server.cli create-device admin-1 ADMIN
   docker compose exec api python -m sync_server.cli list-devices
   ```
5. Poste perdu ou volé : `docker compose exec api python -m sync_server.cli revoke-device clinique-1`
   (son jeton est refusé immédiatement).

La base PostgreSQL n'est **jamais exposée** : seuls Caddy (HTTPS) et l'API sont joignables.
Sauvegardes : `docker compose exec db pg_dump -U pharmacie pharmacie > sauvegarde.sql`.

## Protocole (v1)

Authentification : `Authorization: Bearer <jeton du poste>`.

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/health` | Disponibilité (publique) |
| GET | `/v1/whoami` | Poste identifié par le jeton |
| POST | `/v1/sync/push` | Envoi d'un paquet (500 max) de changements, par `seq` croissant |
| GET | `/v1/sync/pull?after=N&limit=500` | Changements des **autres** postes après le curseur `N` |

**Push** : `{"changes": [{"seq": 12, "table": "sales", "row_id": 7, "op": "I", "payload": {...}}]}`.
Réponse : `{"processed_up_to": 12, "applied": 1, "duplicates": 0, "rejected": []}`.
- *Idempotent* : renvoyer un paquet ne change rien (`duplicates`).
- Un changement invalide (clé étrangère, doublon, colonne inconnue) est **refusé seul**, listé
  dans `rejected` avec la raison, sans bloquer les suivants. Le poste doit alors le consulter.

**Pull** : `{"changes": [{"server_seq", "table", "row_id", "op", "payload"}], "next_cursor": N, "has_more": bool}`.
Le poste conserve `next_cursor` et le renvoie au prochain appel. Un nouveau poste part de `after=0`
et reçoit tout l'historique.

## Limites connues (volontaires à ce stade)

- Un jeton volé permet d'écrire dans **toutes** les tables : une restriction par rôle (la clinique
  ne pourrait pas modifier les produits ni les utilisateurs) est à ajouter après l'envoi initial.
- Conflits : le dernier changement reçu l'emporte pour les tables modifiables (produits, lots…).
- Les contraintes CHECK et les triggers d'immuabilité restent côté poste ; le serveur stocke ce
  que les postes ont validé.

## Développement

Le schéma miroir (`sync_server/sql/0002_mirror.sql`) est **généré** depuis le schéma des postes :
`python -m tools.gen_pg_schema` (depuis la racine du projet principal). Tests :
`pytest tests` (utilise un PostgreSQL embarqué via le paquet `pgserver`).
