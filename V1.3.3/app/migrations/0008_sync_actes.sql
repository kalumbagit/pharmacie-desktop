-- Migration 0008 : synchronisation des actes et des produits sans lot.
-- FICHIER GÉNÉRÉ par `python -m tools.gen_sync_sql` : ne pas modifier à la main.
--
-- * `products` a gagné la colonne `suivi_lot` (migration 0007) : ses triggers de capture sont
--   recréés pour l'inclure dans ce qui est envoyé.
-- * `services` et `sale_service_lines` rejoignent la synchronisation.

DROP TRIGGER sync_products_ai;
DROP TRIGGER sync_products_au;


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
            'updated_at', NEW.updated_at,
            'suivi_lot', NEW.suivi_lot
        ));
END;

CREATE TRIGGER sync_products_au AFTER UPDATE OF code, code_barres, nom_commercial, description, categorie_id, forme, dosage, unite_vente, sous_unite, sous_unites_par_unite, prix_vente, prix_vente_sous_unite, seuil_minimal, statut, created_at, created_by, updated_at, suivi_lot ON products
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
      NEW.updated_at IS NOT OLD.updated_at OR
      NEW.suivi_lot IS NOT OLD.suivi_lot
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
            'updated_at', NEW.updated_at,
            'suivi_lot', NEW.suivi_lot
        ));
END;

-- services
CREATE TRIGGER sync_services_ai AFTER INSERT ON services
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('services', NEW.id, 'I', json_object(
            'id', NEW.id,
            'libelle', NEW.libelle,
            'departement', NEW.departement,
            'prix', NEW.prix,
            'prix_modifiable', NEW.prix_modifiable,
            'is_active', NEW.is_active,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

CREATE TRIGGER sync_services_au AFTER UPDATE OF libelle, departement, prix, prix_modifiable, is_active, created_at, created_by, updated_at ON services
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1) AND (
      NEW.libelle IS NOT OLD.libelle OR
      NEW.departement IS NOT OLD.departement OR
      NEW.prix IS NOT OLD.prix OR
      NEW.prix_modifiable IS NOT OLD.prix_modifiable OR
      NEW.is_active IS NOT OLD.is_active OR
      NEW.created_at IS NOT OLD.created_at OR
      NEW.created_by IS NOT OLD.created_by OR
      NEW.updated_at IS NOT OLD.updated_at
)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('services', NEW.id, 'U', json_object(
            'id', NEW.id,
            'libelle', NEW.libelle,
            'departement', NEW.departement,
            'prix', NEW.prix,
            'prix_modifiable', NEW.prix_modifiable,
            'is_active', NEW.is_active,
            'created_at', NEW.created_at,
            'created_by', NEW.created_by,
            'updated_at', NEW.updated_at
        ));
END;

-- sale_service_lines
CREATE TRIGGER sync_sale_service_lines_ai AFTER INSERT ON sale_service_lines
WHEN (SELECT enabled = 1 AND applying = 0 FROM sync_state WHERE id = 1)
BEGIN
    INSERT INTO sync_outbox (table_name, row_id, op, payload)
    VALUES ('sale_service_lines', NEW.id, 'I', json_object(
            'id', NEW.id,
            'sale_id', NEW.sale_id,
            'service_id', NEW.service_id,
            'libelle', NEW.libelle,
            'departement', NEW.departement,
            'quantite', NEW.quantite,
            'prix_unitaire', NEW.prix_unitaire,
            'remise', NEW.remise,
            'montant_ligne', NEW.montant_ligne
        ));
END;
