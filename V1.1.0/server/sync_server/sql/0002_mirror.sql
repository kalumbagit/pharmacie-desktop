-- Schéma miroir PostgreSQL des tables synchronisées.
-- FICHIER GÉNÉRÉ par `python -m tools.gen_pg_schema` : ne pas modifier à la main.
--
-- Les contraintes CHECK et les triggers d'immuabilité restent côté poste (SQLite) : le
-- serveur stocke fidèlement ce que les postes valident. Les clés étrangères vers les tables
-- non synchronisées (users.role_id -> roles) ne sont pas reprises.

CREATE TABLE "users" (
    "id" BIGINT PRIMARY KEY,
    "identifiant" TEXT NOT NULL,
    "nom" TEXT NOT NULL,
    "prenom" TEXT,
    "password_hash" TEXT NOT NULL,
    "role_id" BIGINT NOT NULL,
    "is_active" BIGINT NOT NULL,
    "must_change_password" BIGINT NOT NULL,
    "created_at" TEXT NOT NULL,
    "created_by" BIGINT,
    "updated_at" TEXT,
    CONSTRAINT "users_identifiant_key" UNIQUE ("identifiant"),
    CONSTRAINT "users_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "users" ("id")
);

CREATE TABLE "categories" (
    "id" BIGINT PRIMARY KEY,
    "nom" TEXT NOT NULL,
    CONSTRAINT "categories_nom_key" UNIQUE ("nom")
);

CREATE TABLE "suppliers" (
    "id" BIGINT PRIMARY KEY,
    "nom" TEXT NOT NULL,
    "telephone" TEXT,
    "adresse" TEXT,
    "statut" TEXT NOT NULL,
    "created_at" TEXT NOT NULL,
    "created_by" BIGINT,
    "updated_at" TEXT,
    CONSTRAINT "suppliers_nom_key" UNIQUE ("nom"),
    CONSTRAINT "suppliers_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "users" ("id")
);

CREATE TABLE "payment_methods" (
    "id" BIGINT PRIMARY KEY,
    "code" TEXT NOT NULL,
    "libelle" TEXT NOT NULL,
    "is_cash" BIGINT NOT NULL,
    "is_active" BIGINT NOT NULL,
    CONSTRAINT "payment_methods_code_key" UNIQUE ("code")
);

CREATE TABLE "products" (
    "id" BIGINT PRIMARY KEY,
    "code" TEXT NOT NULL,
    "code_barres" TEXT,
    "nom_commercial" TEXT NOT NULL,
    "description" TEXT,
    "categorie_id" BIGINT,
    "forme" TEXT,
    "dosage" TEXT,
    "unite_vente" TEXT NOT NULL,
    "sous_unite" TEXT,
    "sous_unites_par_unite" BIGINT NOT NULL,
    "prix_vente" BIGINT NOT NULL,
    "prix_vente_sous_unite" BIGINT,
    "seuil_minimal" BIGINT NOT NULL,
    "statut" TEXT NOT NULL,
    "created_at" TEXT NOT NULL,
    "created_by" BIGINT,
    "updated_at" TEXT,
    CONSTRAINT "products_code_barres_key" UNIQUE ("code_barres"),
    CONSTRAINT "products_code_key" UNIQUE ("code"),
    CONSTRAINT "products_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "users" ("id"),
    CONSTRAINT "products_categorie_id_fkey" FOREIGN KEY ("categorie_id") REFERENCES "categories" ("id")
);

CREATE TABLE "cash_sessions" (
    "id" BIGINT PRIMARY KEY,
    "user_id" BIGINT NOT NULL,
    "ouverte_le" TEXT NOT NULL,
    "fond_ouverture" BIGINT NOT NULL,
    "fermee_le" TEXT,
    "montant_attendu" BIGINT,
    "montant_compte" BIGINT,
    "ecart" BIGINT,
    "statut" TEXT NOT NULL,
    CONSTRAINT "cash_sessions_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users" ("id")
);

CREATE TABLE "lots" (
    "id" BIGINT PRIMARY KEY,
    "product_id" BIGINT NOT NULL,
    "supplier_id" BIGINT NOT NULL,
    "numero_lot" TEXT NOT NULL,
    "date_fabrication" TEXT,
    "date_peremption" TEXT NOT NULL,
    "date_reception" TEXT NOT NULL,
    "quantite_recue" BIGINT NOT NULL,
    "prix_achat_total" BIGINT NOT NULL,
    "statut" TEXT NOT NULL,
    "created_at" TEXT NOT NULL,
    "created_by" BIGINT,
    CONSTRAINT "lots_product_id_numero_lot_key" UNIQUE ("product_id", "numero_lot"),
    CONSTRAINT "lots_created_by_fkey" FOREIGN KEY ("created_by") REFERENCES "users" ("id"),
    CONSTRAINT "lots_supplier_id_fkey" FOREIGN KEY ("supplier_id") REFERENCES "suppliers" ("id"),
    CONSTRAINT "lots_product_id_fkey" FOREIGN KEY ("product_id") REFERENCES "products" ("id")
);

CREATE TABLE "sales" (
    "id" BIGINT PRIMARY KEY,
    "numero_vente" TEXT NOT NULL,
    "token_idempotence" TEXT NOT NULL,
    "date_vente" TEXT NOT NULL,
    "user_id" BIGINT NOT NULL,
    "cash_session_id" BIGINT NOT NULL,
    "client_nom" TEXT,
    "client_telephone" TEXT,
    "montant_brut" BIGINT NOT NULL,
    "remise_globale" BIGINT NOT NULL,
    "taux_taxe_bp" BIGINT NOT NULL,
    "taxes" BIGINT NOT NULL,
    "montant_net" BIGINT NOT NULL,
    "statut" TEXT NOT NULL,
    "annulee_le" TEXT,
    "annulee_par" BIGINT,
    "motif_annulation" TEXT,
    CONSTRAINT "sales_token_idempotence_key" UNIQUE ("token_idempotence"),
    CONSTRAINT "sales_numero_vente_key" UNIQUE ("numero_vente"),
    CONSTRAINT "sales_annulee_par_fkey" FOREIGN KEY ("annulee_par") REFERENCES "users" ("id"),
    CONSTRAINT "sales_cash_session_id_fkey" FOREIGN KEY ("cash_session_id") REFERENCES "cash_sessions" ("id"),
    CONSTRAINT "sales_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users" ("id")
);

CREATE TABLE "sale_lines" (
    "id" BIGINT PRIMARY KEY,
    "sale_id" BIGINT NOT NULL,
    "product_id" BIGINT NOT NULL,
    "lot_id" BIGINT NOT NULL,
    "conditionnement" TEXT NOT NULL,
    "quantite" BIGINT NOT NULL,
    "quantite_base" BIGINT NOT NULL,
    "prix_unitaire" BIGINT NOT NULL,
    "cout_total" BIGINT NOT NULL,
    "remise" BIGINT NOT NULL,
    "montant_ligne" BIGINT NOT NULL,
    CONSTRAINT "sale_lines_lot_id_fkey" FOREIGN KEY ("lot_id") REFERENCES "lots" ("id"),
    CONSTRAINT "sale_lines_product_id_fkey" FOREIGN KEY ("product_id") REFERENCES "products" ("id"),
    CONSTRAINT "sale_lines_sale_id_fkey" FOREIGN KEY ("sale_id") REFERENCES "sales" ("id")
);

CREATE TABLE "payments" (
    "id" BIGINT PRIMARY KEY,
    "reference" TEXT NOT NULL,
    "sale_id" BIGINT NOT NULL,
    "payment_method_id" BIGINT NOT NULL,
    "cash_session_id" BIGINT NOT NULL,
    "type" TEXT NOT NULL,
    "montant" BIGINT NOT NULL,
    "date_paiement" TEXT NOT NULL,
    "user_id" BIGINT NOT NULL,
    "note" TEXT,
    CONSTRAINT "payments_reference_key" UNIQUE ("reference"),
    CONSTRAINT "payments_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users" ("id"),
    CONSTRAINT "payments_cash_session_id_fkey" FOREIGN KEY ("cash_session_id") REFERENCES "cash_sessions" ("id"),
    CONSTRAINT "payments_payment_method_id_fkey" FOREIGN KEY ("payment_method_id") REFERENCES "payment_methods" ("id"),
    CONSTRAINT "payments_sale_id_fkey" FOREIGN KEY ("sale_id") REFERENCES "sales" ("id")
);

CREATE TABLE "invoices" (
    "id" BIGINT PRIMARY KEY,
    "numero_facture" TEXT NOT NULL,
    "sale_id" BIGINT NOT NULL,
    "emise_le" TEXT NOT NULL,
    "emise_par" BIGINT NOT NULL,
    "client_nom" TEXT,
    "client_telephone" TEXT,
    CONSTRAINT "invoices_sale_id_key" UNIQUE ("sale_id"),
    CONSTRAINT "invoices_numero_facture_key" UNIQUE ("numero_facture"),
    CONSTRAINT "invoices_emise_par_fkey" FOREIGN KEY ("emise_par") REFERENCES "users" ("id"),
    CONSTRAINT "invoices_sale_id_fkey" FOREIGN KEY ("sale_id") REFERENCES "sales" ("id")
);

CREATE TABLE "stock_movements" (
    "id" BIGINT PRIMARY KEY,
    "created_at" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "product_id" BIGINT NOT NULL,
    "lot_id" BIGINT NOT NULL,
    "quantite_signee" BIGINT NOT NULL,
    "user_id" BIGINT NOT NULL,
    "motif" TEXT,
    "ref_type" TEXT,
    "ref_id" BIGINT,
    CONSTRAINT "stock_movements_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users" ("id"),
    CONSTRAINT "stock_movements_lot_id_fkey" FOREIGN KEY ("lot_id") REFERENCES "lots" ("id"),
    CONSTRAINT "stock_movements_product_id_fkey" FOREIGN KEY ("product_id") REFERENCES "products" ("id")
);

CREATE TABLE "audit_log" (
    "id" BIGINT PRIMARY KEY,
    "created_at" TEXT NOT NULL,
    "user_id" BIGINT,
    "action" TEXT NOT NULL,
    "entity_type" TEXT,
    "entity_id" BIGINT,
    "details_json" TEXT,
    CONSTRAINT "audit_log_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users" ("id")
);