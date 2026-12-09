-- Actes et produits sans lot (migration 0007 des postes) : tables et colonne ajoutées au miroir.
-- FICHIER GÉNÉRÉ par `python -m tools.gen_pg_schema` : ne pas modifier à la main.
-- Le miroir 0002 est déjà déployé : on ne le modifie jamais, on ajoute une migration.

ALTER TABLE "products" ADD COLUMN "suivi_lot" BIGINT NOT NULL DEFAULT 1;

CREATE TABLE "services" (
    "id" BIGINT PRIMARY KEY,
    "libelle" TEXT NOT NULL,
    "departement" TEXT NOT NULL,
    "prix" BIGINT NOT NULL,
    "prix_modifiable" BIGINT NOT NULL,
    "is_active" BIGINT NOT NULL,
    "created_at" TEXT NOT NULL,
    "created_by" BIGINT,
    "updated_at" TEXT NOT NULL,
    CONSTRAINT "services_libelle_key" UNIQUE ("libelle"),
    CONSTRAINT "services_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "users" ("id")
);

CREATE TABLE "sale_service_lines" (
    "id" BIGINT PRIMARY KEY,
    "sale_id" BIGINT NOT NULL,
    "service_id" BIGINT NOT NULL,
    "libelle" TEXT NOT NULL,
    "departement" TEXT NOT NULL,
    "quantite" BIGINT NOT NULL,
    "prix_unitaire" BIGINT NOT NULL,
    "remise" BIGINT NOT NULL,
    "montant_ligne" BIGINT NOT NULL,
    CONSTRAINT "sale_service_lines_service_id_fkey" FOREIGN KEY ("service_id") REFERENCES "services" ("id"),
    CONSTRAINT "sale_service_lines_sale_id_fkey" FOREIGN KEY ("sale_id") REFERENCES "sales" ("id")
);
