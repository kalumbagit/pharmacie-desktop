-- Migration 0007 : catalogue d'actes, lignes d'actes sur les ventes, produits sans lot.
--
-- * products.suivi_lot : 1 = produit suivi par lot et péremption (comportement historique),
--   0 = produit compté en quantité simple (ex. carnets). Pour ceux-là, l'application crée
--   automatiquement un lot interne à chaque réception : stock, ventes et synchronisation
--   fonctionnent comme avant, sans numéro de lot ni date de péremption visibles.
-- * services : catalogue d'actes (consultation, examens, accouchement...). Pas de stock.
-- * sale_service_lines : lignes d'actes d'une vente. Une vente peut mêler produits (sale_lines)
--   et actes ; paiements, crédit, caisse, annulation et facture restent ceux de la vente.
-- * permission services.edit : gérer le catalogue (administrateur).

ALTER TABLE products
    ADD COLUMN suivi_lot INTEGER NOT NULL DEFAULT 1 CHECK (suivi_lot IN (0, 1));

CREATE TABLE services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    libelle TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(libelle) BETWEEN 2 AND 120),
    departement TEXT NOT NULL CHECK (length(departement) BETWEEN 1 AND 30),
    prix INTEGER NOT NULL CHECK (prix > 0),
    prix_modifiable INTEGER NOT NULL DEFAULT 0 CHECK (prix_modifiable IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    created_by INTEGER REFERENCES users (id),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_services_departement ON services (departement);

CREATE TRIGGER services_no_delete
BEFORE DELETE ON services
BEGIN
    SELECT RAISE(ABORT, 'Un acte ne peut pas être supprimé, désactivez-le');
END;

CREATE TABLE sale_service_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales (id),
    service_id INTEGER NOT NULL REFERENCES services (id),
    libelle TEXT NOT NULL,
    departement TEXT NOT NULL,
    quantite INTEGER NOT NULL CHECK (quantite > 0),
    prix_unitaire INTEGER NOT NULL CHECK (prix_unitaire > 0),
    remise INTEGER NOT NULL DEFAULT 0 CHECK (remise >= 0),
    montant_ligne INTEGER NOT NULL CHECK (montant_ligne >= 0),
    CHECK (remise <= quantite * prix_unitaire),
    CHECK (montant_ligne = quantite * prix_unitaire - remise)
);

CREATE INDEX idx_sale_service_lines_sale ON sale_service_lines (sale_id);
CREATE INDEX idx_sale_service_lines_service ON sale_service_lines (service_id);

CREATE TRIGGER sale_service_lines_no_update
BEFORE UPDATE ON sale_service_lines
BEGIN
    SELECT RAISE(ABORT, 'Une ligne de vente ne peut pas être modifiée');
END;

CREATE TRIGGER sale_service_lines_no_delete
BEFORE DELETE ON sale_service_lines
BEGIN
    SELECT RAISE(ABORT, 'Une ligne de vente ne peut pas être supprimée');
END;

INSERT INTO permissions (code, libelle)
VALUES ('services.edit', 'Gérer le catalogue des actes');

INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
    JOIN permissions p ON p.code = 'services.edit'
WHERE r.code = 'ADMIN';
