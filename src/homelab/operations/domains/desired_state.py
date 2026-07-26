from __future__ import annotations

from ...catalog import Catalog
from ...errors import ConflictError, ValidationError
from ...integrations import DnsRecord
from ...types import JsonObject
from .models import validate_domain


def build_desired_records(config: JsonObject, catalog: Catalog) -> list[DnsRecord]:
    address = str(config["network"].get("server_ip", ""))
    if not address:
        raise ValidationError("No se ha configurado la IP del servidor")
    records: list[DnsRecord] = []
    owners: dict[str, str] = {}
    for app_id, item in config.get("apps", {}).items():
        if not item.get("selected") or item.get("access", "none") == "none":
            continue
        domain = str(item.get("domain", ""))
        if not domain or app_id not in catalog.modules or not catalog.get(app_id).capabilities.dns:
            continue
        normalized = validate_domain(domain)
        if normalized in owners and owners[normalized] != app_id:
            raise ConflictError(f"El dominio {normalized} está asignado a {owners[normalized]} y {app_id}")
        owners[normalized] = app_id
        records.append(DnsRecord(address, normalized, app_id))
    return records
