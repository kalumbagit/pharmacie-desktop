"""Spécification de la synchronisation : QUELLES tables et QUELLES colonnes voyagent.

Source unique, partagée par le générateur de la migration 0005 (tools/gen_sync_sql.py)
et par l'envoi initial des données existantes (app/core/sync_state.py).

Règles de conception (voir la migration 0005) :
- On synchronise les ÉVÉNEMENTS (mouvements, ventes, paiements...), jamais une valeur
  dérivée : `lots.quantite_disponible` est recalculée par chaque poste à partir des
  mouvements (trigger `lots_quantity_only_via_movements`).
- Les données propres à un poste ne voyagent pas (chemins de fichiers, compteurs de
  verrouillage, séquences de numérotation, paramètres locaux).
"""

from __future__ import annotations

# Tables synchronisées. L'ordre ci-dessous est celui des triggers de la migration 0005 : NE PAS
# le modifier (la migration appliquée ne doit pas changer). Pour l'ordre de dépendance des clés
# étrangères, voir SNAPSHOT_ORDER.
SYNC_TABLES: tuple[str, ...] = (
    "categories",
    "suppliers",
    "payment_methods",
    "users",
    "products",
    "cash_sessions",
    "lots",
    "sales",
    "sale_lines",
    "payments",
    "invoices",
    "stock_movements",
    "audit_log",
)

# Ordre de dépendance des clés étrangères : un parent est toujours avant ses enfants.
# Utilisé pour l'envoi initial des données existantes et pour créer le schéma du serveur.
SNAPSHOT_ORDER: tuple[str, ...] = (
    "users",
    "categories",
    "suppliers",
    "payment_methods",
    "products",
    "cash_sessions",
    "lots",
    "sales",
    "sale_lines",
    "payments",
    "invoices",
    "stock_movements",
    "audit_log",
)
assert set(SNAPSHOT_ORDER) == set(SYNC_TABLES)

# Colonnes qui ne sont PAS envoyées (valeur dérivée ou propre au poste).
EXCLUDED_COLUMNS: dict[str, frozenset[str]] = {
    "lots": frozenset({"quantite_disponible"}),
    "users": frozenset({"failed_attempts", "locked_until", "last_login_at"}),
    "invoices": frozenset({"chemin_pdf"}),
}

# Tables dont les lignes ne sont jamais modifiées (triggers `*_no_update`) : on ne
# capture que les insertions.
APPEND_ONLY: frozenset[str] = frozenset(
    {"sale_lines", "payments", "stock_movements", "audit_log"}
)

# Tables dont la suppression est possible (aucun trigger `*_no_delete`) : on capture aussi
# les suppressions. Pour toutes les autres, la suppression est interdite par la base.
DELETABLE: frozenset[str] = frozenset({"categories", "payment_methods"})

# Rôles de poste et plages d'identifiants. La clinique conserve ses numéros actuels ;
# les nouvelles lignes du poste admin démarrent dans une plage distincte, pour que les
# tables écrites des deux côtés (stock_movements, audit_log) ne puissent pas entrer en
# collision.
ROLE_CLINIQUE = "CLINIQUE"
ROLE_ADMIN = "ADMIN"
ID_RANGE_SIZE = 1_000_000_000  # taille de la plage d'identifiants propre à un poste
ID_OFFSETS: dict[str, int] = {ROLE_CLINIQUE: 0, ROLE_ADMIN: ID_RANGE_SIZE}

# Série de numérotation des documents (ventes, factures, paiements) par rôle de poste.
# La clinique garde ses numéros actuels (V-2026-000042) ; l'admin a sa propre série
# (VA-2026-000042), ce qui évite tout doublon entre deux postes qui travaillent hors ligne.
SERIES_TAGS: dict[str, str] = {ROLE_CLINIQUE: "", ROLE_ADMIN: "A"}


def synced_columns(table: str, all_columns: list[str]) -> list[str]:
    """Colonnes envoyées pour une table, dans l'ordre du schéma."""
    excluded = EXCLUDED_COLUMNS.get(table, frozenset())
    return [c for c in all_columns if c not in excluded]