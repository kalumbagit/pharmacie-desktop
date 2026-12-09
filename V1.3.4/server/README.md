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

## Mode test : PostgreSQL existant, sans HTTPS

`docker-compose.yml` ne lance que l'API (le déploiement complet est dans `docker-compose.prod.yml`).

1. Créez une base **dédiée** dans votre PostgreSQL (le serveur crée des tables `users`, `products`,
   `sales`... qui entreraient en conflit avec d'autres tables d'une base existante) :
   ```bash
   docker exec -it <conteneur_postgres> psql -U <utilisateur> -c "CREATE DATABASE pharmacie_sync;"
   ```
2. `cp .env.example .env`, puis renseignez `DATABASE_URL` (hôte `host.docker.internal` si le port 5432
   du conteneur PostgreSQL est publié sur la machine, sinon voir la variante « réseau Docker »).
3. `docker compose up -d --build`, puis `curl http://127.0.0.1:8000/health`.
4. Jetons : `docker compose exec api python -m sync_server.cli create-device clinique-1 CLINIQUE`
   (idem `admin-1 ADMIN`).

L'application des postes n'accepte `http://` que pour la machine elle-même et les **adresses IP du réseau
local** (`127.x`, `10.x`, `172.16-31.x`, `192.168.x`) : le jeton ne doit pas circuler en clair sur Internet.
Un nom de domaine, ou une adresse publique, exige `https://`.

Test sur plusieurs machines du réseau local :
1. Dans `.env` du serveur : `API_BIND=0.0.0.0`, puis `docker compose up -d`.
2. Pare-feu de la machine serveur, si actif (ex. ufw) : `sudo ufw allow from 192.168.0.0/16 to any port 8000 proto tcp`.
3. Adresse de la machine serveur : `hostname -I`. Dans l'application des autres postes : `http://192.168.x.x:8000`.

## Mises à jour imposées aux postes

Le serveur décide si l'application doit être mise à jour. Un seul réglage, trois états :

| Statut | Effet sur un poste **en retard** |
|---|---|
| `OK` | rien (aucun message) |
| `UPDATE_AVAILABLE` | alerte : bandeau dans la barre latérale et une fenêtre d'information par session |
| `UPDATE_REQUIRED` | blocage : écran « Mise à jour obligatoire », et le serveur refuse sa synchronisation (HTTP 426) |

« En retard » = version installée **inférieure à la version visée** (`--version`). Un poste déjà à
jour n'est jamais gêné, même si le statut reste `UPDATE_REQUIRED`.

```bash
# Annoncer une mise à jour (simple alerte)
docker compose exec api python -m sync_server.cli set-release UPDATE_AVAILABLE \
    --version 1.5.0 --message "Nouvelle version : ..." --url https://exemple.cm/pharmacie-1.5.0.exe

# L'imposer (correctif de sécurité...) : les postes en retard sont bloqués
docker compose exec api python -m sync_server.cli set-release UPDATE_REQUIRED \
    --version 1.5.0 --message "Correctif de sécurité obligatoire."

# Tout lever
docker compose exec api python -m sync_server.cli set-release OK

# Voir la politique en cours et les postes en retard ; versions de chaque poste
docker compose exec api python -m sync_server.cli release-status
docker compose exec api python -m sync_server.cli list-devices
```

Chaque changement est conservé dans `app_release_history`.

**Procédure de publication**
1. Changer `APP_VERSION` dans `app/core/version.py`, reconstruire l'exécutable.
2. Distribuer l'exécutable aux postes.
3. `set-release UPDATE_AVAILABLE --version <nouvelle>` pour prévenir ; plus tard, `UPDATE_REQUIRED`
   quand les postes ont eu le temps de se mettre à jour. **Ne passez en `UPDATE_REQUIRED` qu'une fois
   l'exécutable prêt à être distribué** : les caisses en retard sont bloquées.

Précautions
- Appliquer `sql/0005_release_policy.sql` **avant** de redémarrer l'API avec ce code.
- La consigne est mémorisée sur le poste : hors ligne, un poste en retard reste bloqué.
- Une vente en cours n'est jamais interrompue : le blocage s'affiche à l'écran suivant.
- Un poste d'une version antérieure à cette fonction n'annonce pas sa version : il est traité comme
  très ancien et bloqué dès `UPDATE_REQUIRED`.

## Protocole (v1)

Authentification : `Authorization: Bearer <jeton du poste>`.

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/health` | Disponibilité (publique) |
| GET | `/v1/whoami` | Poste identifié par le jeton |
| GET | `/v1/app/status` | Politique de mise à jour applicable à ce poste (version lue dans `X-App-Version`) |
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
