from __future__ import annotations

import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from ..catalog import Catalog
from ..config import ConfigStore
from ..context import AppContext
from ..db import StateStore
from ..errors import CommandError, ConflictError, ValidationError
from ..integrations import DnsRecord, DuckDnsClient, NpmClient, PiHoleClient, ProxyHostRequest
from ..services import DockerService, SecretStore
from .backup import BackupManager
from .hooks import HookExecutor

_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def validate_domain(domain: str) -> str:
    value = domain.strip().lower()
    if len(value) > 253 or "/" in value or ":" in value or " " in value or not _DOMAIN_RE.fullmatch(value):
        raise ValidationError(f"Dominio no válido: {domain}")
    return value


class DomainManager:
    def __init__(
        self,
        context: AppContext,
        config_store: ConfigStore,
        config: dict[str, Any],
        catalog: Catalog,
        state: StateStore,
        docker: DockerService,
        secrets: SecretStore,
        hooks: HookExecutor,
        backup: BackupManager,
        logger=None,
    ) -> None:
        self.context = context
        self.config_store = config_store
        self.config = config
        self.catalog = catalog
        self.state = state
        self.docker = docker
        self.secrets = secrets
        self.hooks = hooks
        self.backup = backup
        self.logger = logger

    def desired_records(self) -> list[DnsRecord]:
        address = str(self.config["network"].get("server_ip", ""))
        if not address:
            raise ValidationError("No se ha configurado la IP del servidor")
        records: list[DnsRecord] = []
        for app_id, item in self.config.get("apps", {}).items():
            if not item.get("selected") or item.get("access", "none") == "none":
                continue
            domain = str(item.get("domain", ""))
            if domain and app_id in self.catalog.modules and self.catalog.get(app_id).capabilities.get("dns"):
                records.append(DnsRecord(address, validate_domain(domain), app_id))
        return records

    def apply(self) -> None:
        npm_state = self.state.application("nginx-proxy-manager")
        if not npm_state:
            raise CommandError("Nginx Proxy Manager no está instalado")
        if self.state.application("pihole"):
            self._apply_pihole()
        self.backup.create("nginx-proxy-manager", reason="pre-domain-config", retention=False)
        email = str(self.config["admin"].get("email", ""))
        password = self.secrets.get("nginx-proxy-manager", "NPM_ADMIN_PASSWORD", 36)
        npm = NpmClient(logger=self.logger)
        try:
            npm.authenticate(email, password)
            npm.check_schema()
            certificate_id = self._certificate(npm)
            self._apply_proxy_hosts(npm, certificate_id)
        finally:
            npm.close()
        self._write_docs()

    def _apply_pihole(self) -> None:
        client = PiHoleClient(self.docker)
        records = self.desired_records()
        previous = set(self.state.managed_dns())
        client.reconcile(records, previous)
        desired_names = {record.domain for record in records}
        for domain in previous - desired_names:
            self.state.remove_managed_dns(domain)
        for record in records:
            self.state.set_managed_dns(record.domain, record.app_id, record.address)

    def _token_file(self) -> Path:
        return Path("/etc/homelab/secrets/duckdns-token")

    def install_duckdns_token(self, token: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", token):
            raise ValidationError("Token DuckDNS no válido")
        temporary = Path(tempfile.mkstemp(prefix="duckdns-token-", dir=self.context.paths.state_dir)[1])
        try:
            temporary.write_text(token + "\n", encoding="utf-8")
            os.chmod(temporary, 0o600)
            self.backup.runner.run(["sudo", "install", "-d", "-m", "0700", "-o", "root", "-g", "root", "/etc/homelab/secrets"])
            self.backup.runner.run(["sudo", "install", "-m", "0600", "-o", "root", "-g", "root", str(temporary), str(self._token_file())])
        finally:
            temporary.unlink(missing_ok=True)

    def _read_root_token(self) -> str:
        result = self.backup.runner.run(["sudo", "cat", str(self._token_file())], check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    def _certificate(self, npm: NpmClient) -> int:
        base = str(self.config["duckdns"].get("base_domain", ""))
        enabled = bool(self.config["duckdns"].get("enabled", False))
        if not enabled or not base:
            return 0
        base = validate_domain(base)
        if not base.endswith(".duckdns.org"):
            raise ValidationError("El certificado automático solo admite dominios DuckDNS")
        token = self._read_root_token()
        if not token:
            if self.context.non_interactive:
                raise CommandError("Falta /etc/homelab/secrets/duckdns-token")
            import getpass

            token = getpass.getpass("Token de DuckDNS: ").strip()
            self.install_duckdns_token(token)
        DuckDnsClient(self._token_file(), logger=self.logger).update(base)
        wildcard = f"*.{base}"
        for certificate in npm.list_certificates():
            if wildcard in certificate.get("domain_names", []):
                return int(certificate.get("id", 0))
        providers = npm.dns_providers()
        if not any((item.get("id") or item.get("name")) == "duckdns" for item in providers):
            raise CommandError("La versión instalada de NPM no anuncia el proveedor DuckDNS")
        return npm.create_certificate(base, str(self.config["admin"]["email"]), token)

    def _lan_subnet(self) -> str:
        raw = str(self.config["network"].get("lan_subnet", ""))
        if not raw:
            raise ValidationError("No se ha detectado la subred LAN")
        try:
            return str(ipaddress.ip_interface(raw).network)
        except ValueError as exc:
            raise ValidationError(f"Subred LAN no válida: {raw}") from exc

    def _apply_proxy_hosts(self, npm: NpmClient, certificate_id: int) -> None:
        existing = npm.list_proxy_hosts()
        by_domain: dict[str, dict[str, Any]] = {}
        for item in existing:
            for domain in item.get("domain_names", []):
                by_domain[str(domain)] = item
        managed = self.state.managed_proxy_hosts()
        desired_apps: set[str] = set()
        base = str(self.config["duckdns"].get("base_domain", ""))
        for app_id, item in self.config.get("apps", {}).items():
            if app_id not in self.catalog.modules or not item.get("selected"):
                continue
            module = self.catalog.get(app_id)
            if not module.proxy.enabled or app_id == "nginx-proxy-manager":
                continue
            access = str(item.get("access", "none"))
            domain = str(item.get("domain", ""))
            if access == "none" or not domain:
                continue
            desired_apps.add(app_id)
            domain = validate_domain(domain)
            advanced_path = module.module_dir / "nginx-advanced.conf"
            advanced = advanced_path.read_text(encoding="utf-8") if advanced_path.is_file() else ""
            if access == "lan":
                advanced = advanced.rstrip() + f"\nallow {self._lan_subnet()};\ndeny all;\n"
            use_certificate = 0
            if certificate_id and base and domain.endswith("." + base) and "." not in domain.removesuffix("." + base):
                use_certificate = certificate_id
            request = ProxyHostRequest(
                domain=domain,
                forward_host=module.proxy.host,
                forward_port=module.proxy.port,
                scheme=module.proxy.scheme,
                websocket=module.proxy.websocket,
                access=access,
                advanced=advanced,
                certificate_id=use_certificate,
            )
            existing_item = by_domain.get(domain)
            managed_item = managed.get(app_id)
            if existing_item and not managed_item:
                raise ConflictError(f"{domain} ya existe en NPM y no fue creado por Homelab Installer")
            if existing_item and managed_item and int(existing_item.get("id", 0)) != int(managed_item.get("remote_id") or 0):
                raise ConflictError(f"{domain} coincide con un Proxy Host manual")
            if managed_item and managed_item.get("remote_id"):
                response = npm.update_proxy_host(int(managed_item["remote_id"]), request)
            else:
                response = npm.create_proxy_host(request)
            remote_id = int(response.get("id", 0))
            if not remote_id:
                raise CommandError(f"NPM no ha confirmado el Proxy Host {domain}")
            self.state.set_managed_proxy(app_id, domain, remote_id, use_certificate or None)
            installed = self.state.application(app_id)
            if installed:
                self.hooks.run(
                    app_id,
                    "post_domain",
                    version=installed["version"],
                    app_dir=Path(self.config["local_root"]) / app_id,
                    storage_paths=installed["storage_paths"],
                    timeout=300,
                )
        for app_id, item in managed.items():
            if app_id in desired_apps:
                continue
            remote_id = item.get("remote_id")
            if remote_id:
                npm.delete_proxy_host(int(remote_id))
            self.state.remove_managed_proxy(app_id)

    def _write_docs(self) -> None:
        root = Path(self.config["local_root"])
        rows = [
            "# Configuración de dominios",
            "",
            f"IP LAN: `{self.config['network'].get('server_ip', '')}`",
            "",
            "| Aplicación | Dominio | Acceso | Destino |",
            "|---|---|---|---|",
        ]
        for app_id, item in self.config.get("apps", {}).items():
            if app_id not in self.catalog.modules or not item.get("selected"):
                continue
            module = self.catalog.get(app_id)
            domain = str(item.get("domain", ""))
            access = str(item.get("access", "none"))
            if not module.proxy.enabled or not domain or access == "none":
                continue
            rows.append(f"| {module.name} | `https://{domain}` | {access} | `{module.proxy.host}:{module.proxy.port}` |")
            app_dir = root / app_id
            app_dir.mkdir(parents=True, exist_ok=True)
            (app_dir / "PROXY-HOSTS.md").write_text(
                f"# {module.name}\n\n"
                f"- Dominio: `{domain}`\n"
                f"- Acceso: `{access}`\n"
                f"- Scheme: `{module.proxy.scheme}`\n"
                f"- Forward Hostname/IP: `{module.proxy.host}`\n"
                f"- Forward Port: `{module.proxy.port}`\n"
                f"- WebSockets: `{str(module.proxy.websocket).lower()}`\n"
                f"- Registro Pi-hole: `{self.config['network'].get('server_ip', '')} {domain}`\n",
                encoding="utf-8",
            )
        report = root / "CONFIGURACION-DOMINIOS.md"
        report.write_text("\n".join(rows) + "\n", encoding="utf-8")
        os.chmod(report, 0o600)
