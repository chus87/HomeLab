from __future__ import annotations

from ...types import JsonObject


def index_proxy_hosts(existing: list[JsonObject]) -> tuple[dict[str, JsonObject], dict[int, JsonObject]]:
    by_domain: dict[str, JsonObject] = {}
    by_id: dict[int, JsonObject] = {}
    for host in existing:
        remote_id = int(host.get("id", 0) or 0)
        if remote_id:
            by_id[remote_id] = host
        domains = host.get("domain_names", [])
        if isinstance(domains, list):
            for domain in domains:
                by_domain[str(domain).lower()] = host
    return by_domain, by_id
