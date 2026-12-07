-- Migration 0005 : préparation de la synchronisation (poste local -> serveur).
-- FICHIER GÉNÉRÉ par `python -m tools.gen_sync_sql` : ne pas modifier à la main.
--
-- * sync_state  : identité du poste, état de synchronisation (une seule ligne).
-- * sync_outbox : journal ordonné des changements à envoyer au serveur.
-- * triggers sync_* : copient chaque changement des tables synchronisées dans le
--   journal, tant que la synchronisation est activée (`enabled = 1`) et que le poste
--   n'est pas en train d'appliquer des données reçues (`applying = 0`).

CREATE TABLE sync_state (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    enabled          INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    applying         INTEGER NOT NULL DEFAULT 0 CHECK (applying IN (0, 1)),
    device_code      TEXT,
    role             TEXT CHECK (role IN ('CLINIQUE', 'ADMIN')),
    id_offset        INTEGER NOT NULL DEFAULT 0,
    last_pulled_seq  INTEGER NOT NULL DEFAULT 0,
    enrolled_at      TEXT
);

INSERT INTO sync_state (id) VALUES (1);

CREATE TABLE sync_outbox (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    table_name  TEXT NOT NULL,
    row_id      INTEGER NOT NULL,
    op          TEXT NOT NULL CHECK (op IN ('I', 'U', 'D')),
    payload     TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    sent_at     TEXT
);

CREATE INDEX idx_sync_outbox_pending ON sync_outbox (seq) WHERE sent_at IS NULL;


-- categories
CREATE TRIGGER sync_categories_ai AFTER INSERT ON categories
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('categories', NEW.id, 'I', json_object(
            'id', NEW.id,
            'nom', NEW.nom
        ));
END;

CREATE TRIGGER sync_categories_au AFTER UPDATE OF nom ON categories
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.nom IS NOT OLD.nom
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('categories', NEW.id, 'U', json_object(
            'id', NEW.id,
            'nom', NEW.nom
        ));
END;

CREATE TRIGGER sync_categories_ad AFTER DELETE ON categories
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('categories', OLD.id, 'D', json_object('id', OLD.id));
END;

-- suppliers
CREATE TRIGGER sync_suppliers_ai AFTER INSERT ON suppliers
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('suppliers', NEW.id, 'I', json_object(
            'id', NEW.id,
            'nom', NEW.nom,
            'telephone', NEW.telephone,
            'adresse', NEW.adresse,
            'statut', NEW.statut,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

CREATE TRIGGER sync_suppliers_au AFTER UPDATE OF nom, telephone, adresse, statut, created_at, created_by, updated_at ON suppliers
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.nom IS NOT OLD.nom OR
      NEW.telephone IS NOT OLD.telephone OR
      NEW.adresse IS NOT OLD.adresse OR
      NEW.statut IS NOT OLD.statut OR
      NEW.created_at IS NOT OLD.created_at OR
      NEW.created_by IS NOT OLD.created_by OR
      NEW.updated_at IS NOT OLD.updated_at
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('suppliers', NEW.id, 'U', json_object(
            'id', NEW.id,
            'nom', NEW.nom,
            'telephone', NEW.telephone,
            'adresse', NEW.adresse,
            'statut', NEW.statut,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

-- payment_methods
CREATE TRIGGER sync_payment_methods_ai AFTER INSERT ON payment_methods
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('payment_methods', NEW.id, 'I', json_object(
            'id', NEW.id,
            'code', NEW.code,
            'libelle', NEW.libelle,
            'is_cash', NEW.is_cash,
            'is_active', NEW.is_active
        ));
END;

CREATE TRIGGER sync_payment_methods_au AFTER UPDATE OF code, libelle, is_cash, is_active ON payment_methods
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.code IS NOT OLD.code OR
      NEW.libelle IS NOT OLD.libelle OR
      NEW.is_cash IS NOT OLD.is_cash OR
      NEW.is_active IS NOT OLD.is_active
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('payment_methods', NEW.id, 'U', json_object(
            'id', NEW.id,
            'code', NEW.code,
            'libelle', NEW.libelle,
            'is_cash', NEW.is_cash,
            'is_active', NEW.is_active
        ));
END;

CREATE TRIGGER sync_payment_methods_ad AFTER DELETE ON payment_methods
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('payment_methods', OLD.id, 'D', json_object('id', OLD.id));
END;

-- users
CREATE TRIGGER sync_users_ai AFTER INSERT ON users
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('users', NEW.id, 'I', json_object(
            'id', NEW.id,
            'identifiant', NEW.identifiant,
            'nom', NEW.nom,
            'prenom', NEW.prenom,
            'password_hash', NEW.password_hash,
            'role_id', NEW.role_id,
            'is_active', NEW.is_active,
            'must_change_password', NEW.must_change_password,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

CREATE TRIGGER sync_users_au AFTER UPDATE OF identifiant, nom, prenom, password_hash, role_id, is_active, must_change_password, created_at, created_by, updated_at ON users
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.identifiant IS NOT OLD.identifiant OR
      NEW.nom IS NOT OLD.nom OR
      NEW.prenom IS NOT OLD.prenom OR
      NEW.password_hash IS NOT OLD.password_hash OR
      NEW.role_id IS NOT OLD.role_id OR
      NEW.is_active IS NOT OLD.is_active OR
      NEW.must_change_password IS NOT OLD.must_change_password OR
      NEW.created_at IS NOT OLD.created_at OR
      NEW.created_by IS NOT OLD.created_by OR
      NEW.updated_at IS NOT OLD.updated_at
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('users', NEW.id, 'U', json_object(
            'id', NEW.id,
            'identifiant', NEW.identifiant,
            'nom', NEW.nom,
            'prenom', NEW.prenom,
            'password_hash', NEW.password_hash,
            'role_id', NEW.role_id,
            'is_active', NEW.is_active,
            'must_change_password', NEW.must_change_password,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

-- products
CREATE TRIGGER sync_products_ai AFTER INSERT ON products
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('products', NEW.id, 'I', json_object(
            'id', NEW.id,
            'code', NEW.code,
            'code_barres', NEW.code_barres,
            'nom_commercial', NEW.nom_commercial,
            'description', NEW.description,
            'categorie_id', NEW.categorie_id,
            'forme', NEW.forme,
            'dosage', NEW.dosage,
            'unite_vente', NEW.unite_vente,
            'sous_unite', NEW.sous_unite,
            'sous_unites_par_unite', NEW.sous_unites_par_unite,
            'prix_vente', NEW.prix_vente,
            'prix_vente_sous_unite', NEW.prix_vente_sous_unite,
            'seuil_minimal', NEW.seuil_minimal,
            'statut', NEW.statut,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

CREATE TRIGGER sync_products_au AFTER UPDATE OF code, code_barres, nom_commercial, description, categorie_id, forme, dosage, unite_vente, sous_unite, sous_unites_par_unite, prix_vente, prix_vente_sous_unite, seuil_minimal, statut, created_at, created_by, updated_at ON products
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.code IS NOT OLD.code OR
      NEW.code_barres IS NOT OLD.code_barres OR
      NEW.nom_commercial IS NOT OLD.nom_commercial OR
      NEW.description IS NOT OLD.description OR
      NEW.categorie_id IS NOT OLD.categorie_id OR
      NEW.forme IS NOT OLD.forme OR
      NEW.dosage IS NOT OLD.dosage OR
      NEW.unite_vente IS NOT OLD.unite_vente OR
      NEW.sous_unite IS NOT OLD.sous_unite OR
      NEW.sous_unites_par_unite IS NOT OLD.sous_unites_par_unite OR
      NEW.prix_vente IS NOT OLD.prix_vente OR
      NEW.prix_vente_sous_unite IS NOT OLD.prix_vente_sous_unite OR
      NEW.seuil_minimal IS NOT OLD.seuil_minimal OR
      NEW.statut IS NOT OLD.statut OR
      NEW.created_at IS NOT OLD.created_at OR
      NEW.created_by IS NOT OLD.created_by OR
      NEW.updated_at IS NOT OLD.updated_at
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('products', NEW.id, 'U', json_object(
            'id', NEW.id,
            'code', NEW.code,
            'code_barres', NEW.code_barres,
            'nom_commercial', NEW.nom_commercial,
            'description', NEW.description,
            'categorie_id', NEW.categorie_id,
            'forme', NEW.forme,
            'dosage', NEW.dosage,
            'unite_vente', NEW.unite_vente,
            'sous_unite', NEW.sous_unite,
            'sous_unites_par_unite', NEW.sous_unites_par_unite,
            'prix_vente', NEW.prix_vente,
            'prix_vente_sous_unite', NEW.prix_vente_sous_unite,
            'seuil_minimal', NEW.seuil_minimal,
            'statut', NEW.statut,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

-- cash_sessions
CREATE TRIGGER sync_cash_sessions_ai AFTER INSERT ON cash_sessions
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('cash_sessions', NEW.id, 'I', json_object(
            'id', NEW.id,
            'user_id', NEW.user_id,
            'ouverte_le', NEW.ouverte_le,
            'fond_ouverture', NEW.fond_ouverture,
            'fermee_le', NEW.fermee_le,
            'montant_attendu', NEW.montant_attendu,
            'montant_compte', NEW.montant_compte,
            'ecart', NEW.ecart,
            'statut', NEW.statut
        ));
END;

CREATE TRIGGER sync_cash_sessions_au AFTER UPDATE OF user_id, ouverte_le, fond_ouverture, fermee_le, montant_attendu, montant_compte, ecart, statut ON cash_sessions
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.user_id IS NOT OLD.user_id OR
      NEW.ouverte_le IS NOT OLD.ouverte_le OR
      NEW.fond_ouverture IS NOT OLD.fond_ouverture OR
      NEW.fermee_le IS NOT OLD.fermee_le OR
      NEW.montant_attendu IS NOT OLD.montant_attendu OR
      NEW.montant_compte IS NOT OLD.montant_compte OR
      NEW.ecart IS NOT OLD.ecart OR
      NEW.statut IS NOT OLD.statut
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('cash_sessions', NEW.id, 'U', json_object(
            'id', NEW.id,
            'user_id', NEW.user_id,
            'ouverte_le', NEW.ouverte_le,
            'fond_ouverture', NEW.fond_ouverture,
            'fermee_le', NEW.fermee_le,
            'montant_attendu', NEW.montant_attendu,
            'montant_compte', NEW.montant_compte,
            'ecart', NEW.ecart,
            'statut', NEW.statut
        ));
END;

-- lots
CREATE TRIGGER sync_lots_ai AFTER INSERT ON lots
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('lots', NEW.id, 'I', json_object(
            'id', NEW.id,
            'product_id', NEW.product_id,
            'supplier_id', NEW.supplier_id,
            'numero_lot', NEW.numero_lot,
            'date_fabrication', NEW.date_fabrication,
            'date_peremption', NEW.date_peremption,
            'date_reception', NEW.date_reception,
            'quantite_recue', NEW.quantite_recue,
            'prix_achat_total', NEW.prix_achat_total,
            'statut', NEW.statut,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by
        ));
END;

CREATE TRIGGER sync_lots_au AFTER UPDATE OF product_id, supplier_id, numero_lot, date_fabrication, date_peremption, date_reception, quantite_recue, prix_achat_total, statut, created_at, created_by ON lots
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.product_id IS NOT OLD.product_id OR
      NEW.supplier_id IS NOT OLD.supplier_id OR
      NEW.numero_lot IS NOT OLD.numero_lot OR
      NEW.date_fabrication IS NOT OLD.date_fabrication OR
      NEW.date_peremption IS NOT OLD.date_peremption OR
      NEW.date_reception IS NOT OLD.date_reception OR
      NEW.quantite_recue IS NOT OLD.quantite_recue OR
      NEW.prix_achat_total IS NOT OLD.prix_achat_total OR
      NEW.statut IS NOT OLD.statut OR
      NEW.created_at IS NOT OLD.created_at OR
      NEW.created_by IS NOT OLD.created_by
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('lots', NEW.id, 'U', json_object(
            'id', NEW.id,
            'product_id', NEW.product_id,
            'supplier_id', NEW.supplier_id,
            'numero_lot', NEW.numero_lot,
            'date_fabrication', NEW.date_fabrication,
            'date_peremption', NEW.date_peremption,
            'date_reception', NEW.date_reception,
            'quantite_recue', NEW.quantite_recue,
            'prix_achat_total', NEW.prix_achat_total,
            'statut', NEW.statut,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by
        ));
END;

-- sales
CREATE TRIGGER sync_sales_ai AFTER INSERT ON sales
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('sales', NEW.id, 'I', json_object(
            'id', NEW.id,
            'numero_vente', NEW.numero_vente,
            'token_idempotence', NEW.token_idempotence,
            'date_vente', NEW.date_vente,
            'user_id', NEW.user_id,
            'cash_session_id', NEW.cash_session_id,
            'client_nom', NEW.client_nom,
            'client_telephone', NEW.client_telephone,
            'montant_brut', NEW.montant_brut,
            'remise_globale', NEW.remise_globale,
            'taux_taxe_bp', NEW.taux_taxe_bp,
            'taxes', NEW.taxes,
            'montant_net', NEW.montant_net,
            'statut', NEW.statut,
            'annulee_le', NEW.annulee_le,
            'annulee_par', NEW.annulee_par,
            'motif_annulation', NEW.motif_annulation
        ));
END;

CREATE TRIGGER sync_sales_au AFTER UPDATE OF numero_vente, token_idempotence, date_vente, user_id, cash_session_id, client_nom, client_telephone, montant_brut, remise_globale, taux_taxe_bp, taxes, montant_net, statut, annulee_le, annulee_par, motif_annulation ON sales
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.numero_vente IS NOT OLD.numero_vente OR
      NEW.token_idempotence IS NOT OLD.token_idempotence OR
      NEW.date_vente IS NOT OLD.date_vente OR
      NEW.user_id IS NOT OLD.user_id OR
      NEW.cash_session_id IS NOT OLD.cash_session_id OR
      NEW.client_nom IS NOT OLD.client_nom OR
      NEW.client_telephone IS NOT OLD.client_telephone OR
      NEW.montant_brut IS NOT OLD.montant_brut OR
      NEW.remise_globale IS NOT OLD.remise_globale OR
      NEW.taux_taxe_bp IS NOT OLD.taux_taxe_bp OR
      NEW.taxes IS NOT OLD.taxes OR
      NEW.montant_net IS NOT OLD.montant_net OR
      NEW.statut IS NOT OLD.statut OR
      NEW.annulee_le IS NOT OLD.annulee_le OR
      NEW.annulee_par IS NOT OLD.annulee_par OR
      NEW.motif_annulation IS NOT OLD.motif_annulation
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('sales', NEW.id, 'U', json_object(
            'id', NEW.id,
            'numero_vente', NEW.numero_vente,
            'token_idempotence', NEW.token_idempotence,
            'date_vente', NEW.date_vente,
            'user_id', NEW.user_id,
            'cash_session_id', NEW.cash_session_id,
            'client_nom', NEW.client_nom,
            'client_telephone', NEW.client_telephone,
            'montant_brut', NEW.montant_brut,
            'remise_globale', NEW.remise_globale,
            'taux_taxe_bp', NEW.taux_taxe_bp,
            'taxes', NEW.taxes,
            'montant_net', NEW.montant_net,
            'statut', NEW.statut,
            'annulee_le', NEW.annulee_le,
            'annulee_par', NEW.annulee_par,
            'motif_annulation', NEW.motif_annulation
        ));
END;

-- sale_lines
CREATE TRIGGER sync_sale_lines_ai AFTER INSERT ON sale_lines
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('sale_lines', NEW.id, 'I', json_object(
            'id', NEW.id,
            'sale_id', NEW.sale_id,
            'product_id', NEW.product_id,
            'lot_id', NEW.lot_id,
            'conditionnement', NEW.conditionnement,
            'quantite', NEW.quantite,
            'quantite_base', NEW.quantite_base,
            'prix_unitaire', NEW.prix_unitaire,
            'cout_total', NEW.cout_total,
            'remise', NEW.remise,
            'montant_ligne', NEW.montant_ligne
        ));
END;

-- payments
CREATE TRIGGER sync_payments_ai AFTER INSERT ON payments
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('payments', NEW.id, 'I', json_object(
            'id', NEW.id,
            'reference', NEW.reference,
            'sale_id', NEW.sale_id,
            'payment_method_id', NEW.payment_method_id,
            'cash_session_id', NEW.cash_session_id,
            'type', NEW.type,
            'montant', NEW.montant,
            'date_paiement', NEW.date_paiement,
            'user_id', NEW.user_id,
            'note', NEW.note
        ));
END;

-- invoices
CREATE TRIGGER sync_invoices_ai AFTER INSERT ON invoices
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('invoices', NEW.id, 'I', json_object(
            'id', NEW.id,
            'numero_facture', NEW.numero_facture,
            'sale_id', NEW.sale_id,
            'emise_le', NEW.emise_le,
            'emise_par', NEW.emise_par,
            'client_nom', NEW.client_nom,
            'client_telephone', NEW.client_telephone
        ));
END;

CREATE TRIGGER sync_invoices_au AFTER UPDATE OF numero_facture, sale_id, emise_le, emise_par, client_nom, client_telephone ON invoices
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.numero_facture IS NOT OLD.numero_facture OR
      NEW.sale_id IS NOT OLD.sale_id OR
      NEW.emise_le IS NOT OLD.emise_le OR
      NEW.emise_par IS NOT OLD.emise_par OR
      NEW.client_nom IS NOT OLD.client_nom OR
      NEW.client_telephone IS NOT OLD.client_telephone
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('invoices', NEW.id, 'U', json_object(
            'id', NEW.id,
            'numero_facture', NEW.numero_facture,
            'sale_id', NEW.sale_id,
            'emise_le', NEW.emise_le,
            'emise_par', NEW.emise_par,
            'client_nom', NEW.client_nom,
            'client_telephone', NEW.client_telephone
        ));
END;

-- stock_movements
CREATE TRIGGER sync_stock_movements_ai AFTER INSERT ON stock_movements
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('stock_movements', NEW.id, 'I', json_object(
            'id', NEW.id,
            'created_at', NEW.created_at,
            'type', NEW.type,
            'product_id', NEW.product_id,
            'lot_id', NEW.lot_id,
            'quantite_signee', NEW.quantite_signee,
            'user_id', NEW.user_id,
            'motif', NEW.motif,
            'ref_type', NEW.ref_type,
            'ref_id', NEW.ref_id
        ));
END;

-- audit_log
CREATE TRIGGER sync_audit_log_ai AFTER INSERT ON audit_log
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('audit_log', NEW.id, 'I', json_object(
            'id', NEW.id,
            'created_at', NEW.created_at,
            'user_id', NEW.user_id,
            'action', NEW.action,
            'entity_type', NEW.entity_type,
            'entity_id', NEW.entity_id,
            'details_json', NEW.details_json
        ));
END;
