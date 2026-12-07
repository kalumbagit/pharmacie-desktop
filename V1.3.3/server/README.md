# Serveur de synchronisation : Pharmacie

PostgreSQL + API FastAPI (HTTPS via Caddy).

Le serveur est le **point central de synchronisation** : la clinique et l'administration conservent chacune leur base SQLite locale et échangent leurs changements via ce serveur.

---

## 1. Architecture

- **PostgreSQL** : stockage central des données synchronisées et journal des changements.
- **FastAPI** : API REST de synchronisation.
- **Caddy** : reverse proxy et gestion automatique du HTTPS en production.
- **Poste clinique** : conserve sa base SQLite locale.
- **Poste administration** : conserve sa base SQLite locale.

Chaque poste possède un jeton d'authentification unique. Le serveur identifie le poste grâce à ce jeton et enregistre les changements reçus dans le journal central.

---

## 2. Déploiement en production (VPS Linux avec Docker)

### 2.1. Préparer le VPS

1. Pointez un nom de domaine vers l'adresse IP du VPS (enregistrement DNS `A`).
2. Ouvrez les ports `80` et `443` dans le pare-feu.
3. Installez Docker et Docker Compose.
4. Copiez le dossier `server/` sur le VPS.

### 2.2. Configurer les variables d'environnement

Depuis le dossier `server/` :

```bash
cp .env.example .env
```

Modifiez le fichier `.env` et renseignez notamment :

- `POSTGRES_PASSWORD` : mot de passe de PostgreSQL.
- `DOMAIN` : nom de domaine utilisé pour le HTTPS.
- Les autres variables nécessaires au serveur.

### 2.3. Démarrer les services

```bash
docker compose up -d --build
```

Cette commande démarre l'infrastructure définie dans le Docker Compose de production.

### 2.4. Vérifier le serveur

```bash
curl https://<votre-domaine>/health
```

Réponse attendue :

```json
{ "status": "ok" }
```

---

## 3. Initialisation et migrations PostgreSQL

Avant de créer les appareils de synchronisation, les tables PostgreSQL doivent être créées.

Le serveur utilise deux scripts SQL :

| Migration         | Contenu                                                                |
| ----------------- | ---------------------------------------------------------------------- |
| `0001_sync.sql`   | Tables propres à la synchronisation : `devices`, `change_log` et index |
| `0002_mirror.sql` | Schéma miroir des tables métier de la pharmacie                        |

Les migrations doivent être exécutées dans l'ordre.

### 3.1. Migration 0001 : schéma de synchronisation

Cette migration crée :

- `devices` : appareils autorisés à se connecter au serveur ;
- `change_log` : journal central des changements reçus ;
- `change_log_ok_idx` : index sur les changements acceptés.

### 3.2. Migration 0002 : schéma miroir

Le fichier `0002_mirror.sql` contient les tables métier synchronisées, notamment :

- `users`
- `categories`
- `suppliers`
- `payment_methods`
- `products`
- `cash_sessions`
- `lots`
- `sales`
- `sale_lines`
- `payments`
- `invoices`
- `stock_movements`
- `audit_log`

Ce fichier est généré automatiquement depuis le schéma SQLite du projet principal.

**Ne pas modifier manuellement `0002_mirror.sql`.**

### 3.3. Appliquer les migrations sur le PostgreSQL du déploiement Docker

Depuis le dossier `server/`, les fichiers SQL étant présents dans le conteneur API, exécutez les migrations dans l'ordre.

Première migration :

```bash
docker compose exec -T api sh -c 'psql "$DATABASE_URL" -v ON_ERROR_STOP=1' < sync_server/sql/0001_sync.sql
```

Deuxième migration :

```bash
docker compose exec -T api sh -c 'psql "$DATABASE_URL" -v ON_ERROR_STOP=1' < sync_server/sql/0002_mirror.sql
```

> Les noms de fichiers doivent correspondre à ceux réellement présents dans `sync_server/sql/`. Si le premier script porte un autre nom, remplacez `0001_sync.sql` par son nom réel.

### 3.4. Vérifier les migrations

Afficher les tables :

```bash
docker compose exec api sh -c 'psql "$DATABASE_URL" -c "\dt"'
```

Vérifier les tables de synchronisation :

```bash
docker compose exec api sh -c 'psql "$DATABASE_URL" -c "\d devices"'
```

```bash
docker compose exec api sh -c 'psql "$DATABASE_URL" -c "\d change_log"'
```

Vérifier les tables miroir :

```bash
docker compose exec api sh -c 'psql "$DATABASE_URL" -c "\dt"'
```

Les tables `devices`, `change_log`, `users`, `products`, `sales`, `lots` et les autres tables miroir doivent apparaître.

### 3.5. Important concernant les migrations

Les scripts SQL actuels utilisent des instructions `CREATE TABLE` classiques.

Ils doivent donc être exécutés :

- lors de la première initialisation d'une base vierge ;
- dans l'ordre chronologique ;
- uniquement si les tables correspondantes n'existent pas déjà.

**Ne rejouez pas les migrations initiales sur une base déjà initialisée**, car PostgreSQL peut retourner des erreurs du type :

```text
ERROR: relation "devices" already exists
```

Pour les évolutions futures du schéma, créer une nouvelle migration numérotée, par exemple :

```text
0003_add_new_column.sql
0004_add_new_table.sql
```

Ne pas modifier les anciennes migrations déjà utilisées en production.

---

## 4. Création des appareils de synchronisation

Une fois les migrations appliquées, créez un jeton par poste.

Les jetons sont affichés une seule fois. Ils doivent être copiés immédiatement dans l'application correspondante et conservés de manière sécurisée.

### Créer le poste clinique

```bash
docker compose exec api python -m sync_server.cli create-device clinique-1 CLINIQUE
```

### Créer le poste administration

```bash
docker compose exec api python -m sync_server.cli create-device admin-1 ADMIN
```

### Lister les appareils

```bash
docker compose exec api python -m sync_server.cli list-devices
```

### Révoquer un appareil

En cas de perte, de vol ou de compromission d'un poste :

```bash
docker compose exec api python -m sync_server.cli revoke-device clinique-1
```

Le jeton de cet appareil sera refusé par le serveur.

---

## 5. Sauvegarde PostgreSQL

Pour sauvegarder la base :

```bash
docker compose exec db pg_dump -U pharmacie pharmacie > sauvegarde.sql
```

Cette commande crée un dump SQL sur la machine qui exécute Docker Compose.

Il est recommandé de :

- réaliser des sauvegardes régulières ;
- stocker les sauvegardes sur un support distinct du VPS ;
- protéger les sauvegardes contenant des données sensibles ;
- tester régulièrement la restauration.

---

## 6. Mode test : PostgreSQL existant, sans HTTPS

Le fichier `docker-compose.yml` lance uniquement l'API.

Le déploiement complet avec PostgreSQL et Caddy est défini dans `docker-compose.prod.yml`.

### 6.1. Créer une base dédiée

Le serveur crée des tables métier telles que `users`, `products`, `sales`, etc.

Il est donc nécessaire d'utiliser une base dédiée afin d'éviter tout conflit avec les tables d'une base PostgreSQL existante.

Exemple :

```bash
docker exec -it <conteneur_postgres> psql -U <utilisateur> -c "CREATE DATABASE pharmacie_sync;"
```

### 6.2. Configurer le serveur

```bash
cp .env.example .env
```

Renseignez `DATABASE_URL`.

Si PostgreSQL tourne dans un conteneur dont le port `5432` est publié sur la machine hôte, vous pouvez utiliser `host.docker.internal` comme hôte selon votre configuration Docker.

### 6.3. Démarrer l'API

```bash
docker compose up -d --build
```

Vérifiez que l'API répond :

```bash
curl http://127.0.0.1:8000/health
```

Réponse attendue :

```json
{ "status": "ok" }
```

### 6.4. Appliquer les migrations

Appliquez les migrations PostgreSQL décrites dans la section **3. Initialisation et migrations PostgreSQL**, en utilisant la base configurée dans `DATABASE_URL`.

Puis créez les appareils :

```bash
docker compose exec api python -m sync_server.cli create-device clinique-1 CLINIQUE
```

Pour l'administration :

```bash
docker compose exec api python -m sync_server.cli create-device admin-1 ADMIN
```

---

## 7. Test sur plusieurs machines du réseau local

Pour tester la synchronisation entre plusieurs postes sur un réseau local :

### 7.1. Configurer l'écoute réseau

Dans le fichier `.env` du serveur :

```env
API_BIND=0.0.0.0
```

Redémarrez l'API :

```bash
docker compose up -d
```

### 7.2. Configurer le pare-feu

Si UFW est actif, autorisez l'accès depuis le réseau local.

Exemple pour un réseau `192.168.0.0/16` :

```bash
sudo ufw allow from 192.168.0.0/16 to any port 8000 proto tcp
```

Adaptez le réseau à votre configuration réelle.

### 7.3. Récupérer l'adresse IP du serveur

```bash
hostname -I
```

### 7.4. Configurer les autres postes

Dans les applications clientes, utilisez l'adresse IP du serveur :

```text
http://192.168.x.x:8000
```

Remplacez l'adresse par l'IP réelle du serveur.

L'application cliente n'accepte `http://` que pour les connexions locales ou les adresses IP du réseau privé :

- `127.x.x.x`
- `10.x.x.x`
- `172.16.x.x` à `172.31.x.x`
- `192.168.x.x`

Un nom de domaine ou une adresse IP publique nécessite `https://`.

Le jeton ne doit pas circuler en clair sur Internet.

---

## 8. Protocole de synchronisation v1

### Authentification

Toutes les routes de synchronisation nécessitent un jeton :

```http
Authorization: Bearer <jeton du poste>
```

### Routes

| Méthode | Route                             | Rôle                                        |
| ------- | --------------------------------- | ------------------------------------------- |
| GET     | `/health`                         | Vérifier la disponibilité (publique)        |
| GET     | `/v1/whoami`                      | Identifier le poste associé au jeton        |
| POST    | `/v1/sync/push`                   | Envoyer les changements au serveur          |
| GET     | `/v1/sync/pull?after=N&limit=500` | Récupérer les changements des autres postes |

### Push

Le poste envoie un paquet de changements, avec un maximum de 500 changements par paquet.

Exemple :

```json
{
  "changes": [
    {
      "seq": 12,
      "table": "sales",
      "row_id": 7,
      "op": "I",
      "payload": {}
    }
  ]
}
```

Réponse :

```json
{
  "processed_up_to": 12,
  "applied": 1,
  "duplicates": 0,
  "rejected": []
}
```

#### Comportement du Push

- **Idempotence** : renvoyer un paquet déjà reçu ne réapplique pas les changements. Les doublons sont comptabilisés dans `duplicates`.
- **Changements invalides** : un changement invalide (clé étrangère, doublon, colonne inconnue, etc.) est rejeté individuellement.
- **Isolation des rejets** : un changement rejeté ne bloque pas les suivants.
- **Rejets** : les changements rejetés sont retournés dans `rejected`, avec la raison du rejet.

Le poste client doit traiter les rejets et ne pas considérer les changements refusés comme correctement synchronisés.

### Pull

Exemple de réponse :

```json
{
  "changes": [
    {
      "server_seq": 15,
      "table": "products",
      "row_id": 3,
      "op": "U",
      "payload": {}
    }
  ],
  "next_cursor": 15,
  "has_more": false
}
```

Le poste conserve `next_cursor` et le transmet au prochain appel.

Un nouveau poste démarre avec :

```text
after=0
```

Il reçoit alors l'historique disponible des changements.

Le serveur renvoie les changements des autres postes, et non ceux du poste à l'origine du changement.

---

## 9. Limites connues

Les limites suivantes sont volontaires à ce stade du développement :

- **Restrictions par rôle non implémentées** : un jeton volé permet d'écrire dans toutes les tables. Une restriction par rôle devra être ajoutée afin que la clinique ne puisse pas modifier certaines tables réservées à l'administration.
- **Gestion des conflits** : le dernier changement reçu l'emporte pour les tables modifiables (produits, lots, etc.).
- **Validation** : les contraintes `CHECK` et les triggers d'immuabilité restent côté poste SQLite. Le serveur stocke les données validées par les postes.
- **Sécurité des jetons** : chaque poste doit conserver son jeton de manière sécurisée. Un jeton compromis doit être révoqué immédiatement.
- **HTTPS** : les connexions en dehors du réseau local doivent obligatoirement utiliser HTTPS.

---

## 10. Développement

### Générer le schéma miroir PostgreSQL

Le schéma miroir est généré depuis le schéma SQLite du projet principal.

Depuis la racine du projet principal :

```bash
python -m tools.gen_pg_schema
```

Le fichier généré est :

```text
server/sync_server/sql/0002_mirror.sql
```

**Ne modifiez pas manuellement ce fichier.** Modifiez le schéma source SQLite, puis régénérez le schéma miroir.

### Tests

Les tests utilisent un PostgreSQL embarqué via le paquet `pgserver`.

Depuis la racine du projet :

```bash
pytest tests
```

### Organisation des migrations

```text
server/
└── sync_server/
    └── sql/
        ├── 0001_sync.sql
        └── 0002_mirror.sql
```

Les migrations doivent être versionnées dans Git.

Pour toute évolution future du schéma PostgreSQL :

1. Créer une nouvelle migration numérotée.
2. Ne pas modifier les migrations déjà déployées.
3. Appliquer la nouvelle migration sur la base de test.
4. Vérifier les tables et les contraintes.
5. Exécuter les tests.
6. Appliquer la migration sur le serveur de production.
7. Sauvegarder la base avant toute migration en production.
