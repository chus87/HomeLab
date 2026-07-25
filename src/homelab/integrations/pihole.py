from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ..errors import CommandError
from ..services import DockerService


@dataclass(frozen=True, slots=True)
class DnsRecord:
    address: str
    domain: str
    app_id: str = ""


class PiHoleClient:
    def __init__(self, docker: DockerService, container: str = "pihole") -> None:
        self.docker = docker
        self.container = container

    def list_local_records(self) -> list[str]:
        result = self.docker.run(["exec", self.container, "pihole-FTL", "--config", "dns.hosts"], check=False)
        if result.returncode != 0:
            raise CommandError("No se pudieron leer los registros locales de Pi-hole")
        match = re.search(r"\[[\s\S]*\]", result.stdout)
        if not match:
            return []
        data = json.loads(match.group(0))
        return [str(item) for item in data]

    def replace_local_records(self, records: list[str]) -> None:
        payload = json.dumps(records, separators=(",", ":"))
        self.docker.run(["exec", self.container, "pihole-FTL", "--config", "dns.hosts", payload])
        self.docker.run(["exec", self.container, "pihole", "reloaddns"], check=False)

    def reconcile(self, desired: list[DnsRecord], previously_managed: set[str]) -> None:
        current = self.list_local_records()
        desired_domains = {record.domain.lower() for record in desired}
        managed_names = previously_managed | desired_domains
        result: list[str] = []
        for item in current:
            parts = str(item).split()
            names = {part.lower() for part in parts[1:]}
            if names & managed_names:
                continue
            result.append(str(item))
        result.extend(f"{record.address} {record.domain}" for record in desired)
        self.replace_local_records(result)
