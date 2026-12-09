"""Catalogue d'actes : consultations, examens, accouchements, soins...

Un acte n'a ni stock ni lot. Il se facture dans une vente (voir SaleService) avec les mêmes
paiements, la même caisse et la même facture que les produits. Libellé, département et prix
sont recopiés sur la ligne de vente au moment de la facturation : modifier le catalogue ne
change jamais une facture déjà émise.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass

from app.core.database import transaction
from app.core.enums import Departement
from app.core.errors import BusinessRuleError, ValidationError
from app.core.security import Permission, UserContext
from app.models import Service
from app.repositories import AuditRepository, ServiceRepository

MAX_PRICE = 100_000_000


@dataclass(frozen=True)
class ServiceInput:
    libelle: str
    departement: Departement | str = Departement.CONSULTATION
    prix: int = 0
    # True : le prix peut être saisi à la facturation (forfaits, soins de montant variable).
    prix_modifiable: bool = False


def _key(label: str) -> str:
    """Forme de comparaison d'un libellé : sans casse ni accents (« Échographie » = « echographie »).
    La contrainte UNIQUE de SQLite ne couvre que les majuscules ASCII."""
    decomposed = unicodedata.normalize("NFKD", label)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _clean(data: ServiceInput) -> dict[str, object]:
    libelle = " ".join(data.libelle.split())
    if not libelle:
        raise ValidationError("Le champ « Libellé » est obligatoire.")
    if not 2 <= len(libelle) <= 120:
        raise ValidationError("Le libellé doit contenir de 2 à 120 caractères.")

    try:
        departement = Departement(str(data.departement).upper()).value
    except ValueError:
        raise ValidationError("Département invalide.") from None

    if not isinstance(data.prix, int) or isinstance(data.prix, bool):
        raise ValidationError("Le prix doit être un nombre entier (FCFA).")
    if not 1 <= data.prix <= MAX_PRICE:
        raise ValidationError("Le prix doit être supérieur à 0.")

    return {
        "libelle": libelle,
        "departement": departement,
        "prix": data.prix,
        "prix_modifiable": int(bool(data.prix_modifiable)),
    }


class ServiceCatalog:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._services = ServiceRepository(conn)
        self._audit = AuditRepository(conn)

    # --- lecture -------------------------------------------------------------------
    def list_services(
        self, ctx: UserContext, search: str = "", only_active: bool = False
    ) -> list[Service]:
        """Catalogue complet (gestion)."""
        ctx.require(Permission.SERVICES_EDIT)
        return self._services.list(search, only_active)

    def list_for_billing(self, ctx: UserContext, search: str = "") -> list[Service]:
        """Actes proposés à la caisse : actifs uniquement, pour qui peut vendre."""
        ctx.require(Permission.SALES_CREATE)
        return self._services.list(search, only_active=True)

    def get_service(self, ctx: UserContext, service_id: int) -> Service:
        ctx.require(Permission.SERVICES_EDIT)
        return self._require(service_id)

    # --- écriture ------------------------------------------------------------------
    def create_service(self, ctx: UserContext, data: ServiceInput) -> Service:
        ctx.require(Permission.SERVICES_EDIT)
        values = _clean(data)
        with transaction(self._conn):
            self._ensure_label_free(str(values["libelle"]), service_id=None)
            service_id = self._services.insert(values, ctx.user_id)
            self._audit.add(
                user_id=ctx.user_id,
                action="SERVICE_CREATED",
                entity_type="service",
                entity_id=service_id,
                details={
                    "libelle": values["libelle"],
                    "departement": values["departement"],
                    "prix": values["prix"],
                },
            )
            return self._require(service_id)

    def update_service(self, ctx: UserContext, service_id: int, data: ServiceInput) -> Service:
        ctx.require(Permission.SERVICES_EDIT)
        values = _clean(data)
        with transaction(self._conn):
            old = self._require(service_id)
            self._ensure_label_free(str(values["libelle"]), service_id=service_id)
            self._services.update(service_id, values)
            details: dict[str, object] = {"libelle": values["libelle"]}
            if old.prix != values["prix"]:
                details["prix"] = [old.prix, values["prix"]]
            if old.departement != values["departement"]:
                details["departement"] = [old.departement, values["departement"]]
            self._audit.add(
                user_id=ctx.user_id,
                action="SERVICE_UPDATED",
                entity_type="service",
                entity_id=service_id,
                details=details,
            )
            return self._require(service_id)

    def set_active(self, ctx: UserContext, service_id: int, active: bool) -> Service:
        """Un acte n'est jamais supprimé (il apparaît sur des factures) : on le désactive."""
        ctx.require(Permission.SERVICES_EDIT)
        with transaction(self._conn):
            self._require(service_id)
            self._services.update(service_id, {"is_active": int(active)})
            self._audit.add(
                user_id=ctx.user_id,
                action="SERVICE_ACTIVATED" if active else "SERVICE_DEACTIVATED",
                entity_type="service",
                entity_id=service_id,
            )
            return self._require(service_id)

    # --- interne -------------------------------------------------------------------
    def _require(self, service_id: int) -> Service:
        service = self._services.get(service_id)
        if service is None:
            raise BusinessRuleError("Acte introuvable.")
        return service

    def _ensure_label_free(self, libelle: str, service_id: int | None) -> None:
        wanted = _key(libelle)
        for other in self._services.list():
            if other.id != service_id and _key(other.libelle) == wanted:
                raise BusinessRuleError(f"L'acte « {other.libelle} » existe déjà.")
