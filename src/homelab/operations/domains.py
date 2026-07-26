from __future__ import annotations

import ipaddress
import os
import re
import tempfile
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable

from ..atomic import atomic_write_bytes, atomic_write_text
from ..catalog import Catalog
from ..config import ConfigStore
from ..context import AppContext
from ..db import StateStore
from ..errors import CommandError, ConflictError, RollbackError, ValidationError
from ..integrations import DnsRecord, DuckDnsClient, NpmClient, PiHoleClient, ProxyHostRequest
from ..services import DockerService, SecretStore
from ..types import JsonObject
from .backup import BackupManager
from .hooks import HookExecutor

_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


@dataclass(frozen=True, slots=True)
class _ProxyMutation:
    action: str
    app_id: str
    remote_id: int
    previous: JsonObject | None = None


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
        config: JsonObject,
        catalog: Catalog,
        state: StateStore,
        docker: DockerService,
        secrets: SecretStore,
        hooks: HookExecutor,
        backup: BackupManager,
        logger=None,
        *,
        pihole_factory: Callable[[], PiHoleClient] | None = None,
        npm_factory: Callable[[], NpmClient] | None = None,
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
        self.pihole_factory = pihole_factory or (lambda: PiHoleClient(self.docker))
        self.npm_factory = npm_factory or (lambda: NpmClient(logger=self.logger))

    def desired_records(self) -> list[DnsRecord]:
        address = str(self.config["network"].get("server_ip", ""))
        if not address:
            raise ValidationError("No se ha configurado la IP del servidor")
        records: list[DnsRecord] = []
        owners: dict[str, str] = {}
        for app_id, item in self.config.get("apps", {}).items():
            if not item.get("selected") or item.get("access", "none") == "none":
                continue
            domain = str(item.get("domain", ""))
            if domain and app_id in self.catalog.modules and self.catalog.get(app_id).capabilities.dns:
                normalized = validate_domain(domain)
                if normalized in owners and owners[normalized] != app_id:
                    raise ConflictError(
                        f"El dominio {normalized} está asignado a {owners[normalized]} y {app_id}"
                    )
                owners[normalized] = app_id
                records.append(DnsRecord(address, normalized, app_id))
        return records

    def _docs_snapshot(self) -> dict[Path, bytes | None]:
        root = Path(self.config["local_root"])
        paths = [root / "CONFIGURACION-DOMINIOS.md"]
        paths.extend(root / app_id / "PROXY-HOSTS.md" for app_id in self.catalog.modules)
        snapshot: dict[Path, bytes | None] = {}
        for path in paths:
            if path.is_symlink():
                raise ConflictError(f"Se rechaza el documento enlazado {path}")
            snapshot[path] = path.read_bytes() if path.is_file() else None
        return snapshot

    @staticmethod
    def _restore_docs(snapshot: dict[Path, bytes | None]) -> None:
        for path, content in snapshot.items():
            if path.is_symlink():
                raise ConflictError(f"Se rechaza restaurar sobre un enlace simbólico: {path}")
            if content is None:
                path.unlink(missing_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(path, content, mode=0o600)

    def _rollback_proxy_journal(
        self,
        npm: NpmClient,
        journal: list[_ProxyMutation],
        managed_snapshot: dict[str, JsonObject],
    ) -> None:
        restored_state = deepcopy(managed_snapshot)
        live_ids = {int(item.get("id", 0)) for item in npm.list_proxy_hosts() if item.get("id")}
        for mutation in reversed(journal):
            if mutation.action == "create":
                if mutation.remote_id in live_ids:
                    npm.delete_proxy_host(mutation.remote_id)
                    live_ids.discard(mutation.remote_id)
                continue
            if mutation.previous is None:
                raise RollbackError(f"Falta el estado anterior del Proxy Host de {mutation.app_id}")
            if mutation.action == "update" and mutation.remote_id in live_ids:
                response = npm.restore_proxy_host(mutation.remote_id, mutation.previous)
            elif mutation.action in {"update", "delete"}:
                response = npm.recreate_proxy_host(mutation.previous)
            else:
                raise RollbackError(f"Mutación de Proxy Host desconocida: {mutation.action}")
            restored_id = int(response.get("id", 0))
            if not restored_id:
                raise RollbackError(f"NPM no confirmó la restauración del Proxy Host de {mutation.app_id}")
            live_ids.add(restored_id)
            if mutation.app_id in restored_state:
                restored_state[mutation.app_id]["remote_id"] = restored_id
        self.state.restore_managed_proxy_hosts(restored_state)

    def _restore_post_domain_hooks(self, managed_snapshot: dict[str, JsonObject]) -> None:
        restored_config = deepcopy(self.config)
        for app_id, item in managed_snapshot.items():
            installed = self.state.installed_application(app_id)
            if not installed or app_id not in self.catalog.modules:
                continue
            restored_config.setdefault("apps", {}).setdefault(app_id, {})["domain"] = str(item["domain"])
            self.hooks.run(
                app_id,
                "post_domain",
                version=installed.version,
                app_dir=Path(self.config["local_root"]) / app_id,
                storage_paths=dict(installed.storage_paths),
                timeout=300,
                config_override=restored_config,
            )

    def apply(self) -> None:
        npm_state = self.state.installed_application("nginx-proxy-manager")
        if not npm_state:
            raise CommandError("Nginx Proxy Manager no está instalado")

        operation_id = self.state.begin_operation("domains")
        dns_state_snapshot = {
            record.domain: record.to_mapping()
            for record in self.state.managed_dns_records()
        }
        proxy_state_snapshot = {
            record.app_id: record.to_mapping()
            for record in self.state.managed_proxy_host_records()
        }
        docs_snapshot = self._docs_snapshot()
        pihole: PiHoleClient | None = None
        pihole_records_snapshot: list[str] | None = None
        npm: NpmClient | None = None
        proxy_journal: list[_ProxyMutation] = []
        proxy_state_restored = False
        created_certificate = 0

        try:
            self.state.step(operation_id, "nginx-proxy-manager", "safety-backup", "running")
            backup = self.backup.create("nginx-proxy-manager", reason="pre-domain-config", retention=False)
            self.state.step(
                operation_id,
                "nginx-proxy-manager",
                "safety-backup",
                "succeeded",
                str(backup["backup_id"]),
            )

            if self.state.installed_application("pihole"):
                self.state.step(operation_id, "pihole", "dns", "running")
                pihole = self.pihole_factory()
                pihole_records_snapshot = pihole.list_local_records()
                self._apply_pihole(pihole)
                self.state.step(operation_id, "pihole", "dns", "succeeded")

            email = str(self.config["admin"].get("email", ""))
            password = self.secrets.get("nginx-proxy-manager", "NPM_ADMIN_PASSWORD", 36)
            npm = self.npm_factory()
            npm.authenticate(email, password)
            npm.check_schema()
            certificate_id, created_certificate = self._certificate(npm)
            self.state.step(operation_id, "nginx-proxy-manager", "proxy-hosts", "running")
            self._apply_proxy_hosts(npm, certificate_id, proxy_journal)
            self.state.step(operation_id, "nginx-proxy-manager", "proxy-hosts", "succeeded")
            self._write_docs()
            self.state.finish_operation(operation_id, "succeeded")
        except BaseException as exc:
            rollback_errors: list[str] = []
            if npm is not None:
                try:
                    self._rollback_proxy_journal(npm, proxy_journal, proxy_state_snapshot)
                    proxy_state_restored = True
                    if created_certificate:
                        npm.delete_certificate(created_certificate)
                    if proxy_journal:
                        self._restore_post_domain_hooks(proxy_state_snapshot)
                except BaseException as rollback_exc:
                    rollback_errors.append(f"NPM: {rollback_exc}")
            try:
                if pihole is not None and pihole_records_snapshot is not None:
                    pihole.replace_local_records(pihole_records_snapshot)
                self.state.restore_managed_dns(dns_state_snapshot)
            except BaseException as rollback_exc:
                rollback_errors.append(f"Pi-hole: {rollback_exc}")
            try:
                if not proxy_state_restored:
                    self.state.restore_managed_proxy_hosts(proxy_state_snapshot)
                self._restore_docs(docs_snapshot)
            except BaseException as rollback_exc:
                rollback_errors.append(f"estado/documentación: {rollback_exc}")

            rollback_status = "failed" if rollback_errors else "succeeded"
            self.state.finish_operation(
                operation_id,
                "failed",
                error_type=type(exc).__name__,
                error_message=str(exc),
                rollback_status=rollback_status,
            )
            if rollback_errors:
                raise RollbackError(
                    f"Falló la configuración de dominios y también su rollback: {'; '.join(rollback_errors)}"
                ) from exc
            raise
        finally:
            if npm is not None:
                npm.close()

    def _apply_pihole(self, client: PiHoleClient | None = None) -> None:
        client = client or self.pihole_factory()
        records = self.desired_records()
        previous = {record.domain for record in self.state.managed_dns_records()}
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
            self.backup.runner.run(
                ["sudo", "install", "-d", "-m", "0700", "-o", "root", "-g", "root", "/etc/homelab/secrets"]
            )
            self.backup.runner.run(
                [
                    "sudo",
                    "install",
                    "-m",
                    "0600",
                    "-o",
                    "root",
                    "-g",
                    "root",
                    str(temporary),
                    str(self._token_file()),
                ]
            )
        finally:
            temporary.unlink(missing_ok=True)

    def _read_root_token(self) -> str:
        result = self.backup.runner.run(["sudo", "cat", str(self._token_file())], check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    def _certificate(self, npm: NpmClient) -> tuple[int, int]:
        base = str(self.config["duckdns"].get("base_domain", ""))
        enabled = bool(self.config["duckdns"].get("enabled", False))
        if not enabled or not base:
            return 0, 0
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
        for certificate in npm.certificates():
            if wildcard in certificate.domain_names:
                return certificate.certificate_id, 0
        providers = npm.providers()
        if not any(
            (item.provider_id or item.name) == "duckdns"
            for item in providers
        ):
            raise CommandError("La versión instalada de NPM no anuncia el proveedor DuckDNS")
        certificate_id = npm.create_certificate(base, str(self.config["admin"]["email"]), token)
        return certificate_id, certificate_id

    def _lan_subnet(self) -> str:
        raw = str(self.config["network"].get("lan_subnet", ""))
        if not raw:
            raise ValidationError("No se ha detectado la subred LAN")
        try:
            return str(ipaddress.ip_interface(raw).network)
        except ValueError as exc:
            raise ValidationError(f"Subred LAN no válida: {raw}") from exc

    def _assigned_proxy_domains(self) -> dict[str, str]:
        assigned: dict[str, str] = {}
        for app_id, settings in self.config.get("apps", {}).items():
            if app_id not in self.catalog.modules or not settings.get("selected"):
                continue
            module = self.catalog.get(app_id)
            access = str(settings.get("access", "none"))
            domain = str(settings.get("domain", ""))
            if not module.proxy.enabled or app_id == "nginx-proxy-manager" or access == "none" or not domain:
                continue
            normalized = validate_domain(domain)
            owner = assigned.get(normalized)
            if owner is not None and owner != app_id:
                raise ConflictError(f"El dominio {normalized} está asignado a {owner} y {app_id}")
            assigned[normalized] = app_id
        return assigned

    @staticmethod
    def _index_proxy_hosts(
        existing: list[JsonObject],
    ) -> tuple[dict[str, JsonObject], dict[int, JsonObject]]:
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

    def _proxy_request(
        self,
        app_id: str,
        settings: JsonObject,
        certificate_id: int,
        base_domain: str,
    ) -> ProxyHostRequest:
        module = self.catalog.get(app_id)
        domain = validate_domain(str(settings.get("domain", "")))
        advanced_path = module.module_dir / "nginx-advanced.conf"
        advanced = advanced_path.read_text(encoding="utf-8") if advanced_path.is_file() else ""
        access = str(settings.get("access", "none"))
        if access == "lan":
            advanced = advanced.rstrip() + f"\nallow {self._lan_subnet()};\ndeny all;\n"
        use_certificate = 0
        if (
            certificate_id
            and base_domain
            and domain.endswith("." + base_domain)
            and "." not in domain.removesuffix("." + base_domain)
        ):
            use_certificate = certificate_id
        return ProxyHostRequest(
            domain=domain,
            forward_host=module.proxy.host,
            forward_port=module.proxy.port,
            scheme=module.proxy.scheme,
            websocket=module.proxy.websocket,
            access=access,
            advanced=advanced,
            certificate_id=use_certificate,
        )

    def _reconcile_proxy_host(
        self,
        npm: NpmClient,
        app_id: str,
        request: ProxyHostRequest,
        existing_by_domain: dict[str, JsonObject],
        existing_by_id: dict[int, JsonObject],
        managed: dict[str, JsonObject],
        journal: list[_ProxyMutation],
    ) -> int:
        existing = existing_by_domain.get(request.domain)
        managed_item = managed.get(app_id)
        if existing and not managed_item:
            raise ConflictError(f"{request.domain} ya existe en NPM y no fue creado por Homelab Installer")
        if existing and managed_item and int(existing.get("id", 0)) != int(managed_item.get("remote_id") or 0):
            raise ConflictError(f"{request.domain} coincide con un Proxy Host manual")

        if managed_item and managed_item.get("remote_id"):
            managed_id = int(managed_item["remote_id"])
            previous = existing_by_id.get(managed_id)
            if previous is None:
                raise ConflictError(f"El Proxy Host gestionado de {app_id} ya no existe en NPM")
            response = npm.update_proxy_host(managed_id, request)
            remote_id = int(response.get("id", 0))
            if remote_id:
                journal.append(_ProxyMutation("update", app_id, remote_id, deepcopy(previous)))
        else:
            response = npm.create_proxy_host(request)
            remote_id = int(response.get("id", 0))
            if remote_id:
                journal.append(_ProxyMutation("create", app_id, remote_id))
        if not remote_id:
            raise CommandError(f"NPM no ha confirmado el Proxy Host {request.domain}")
        return remote_id

    def _run_post_domain_hook(self, app_id: str) -> None:
        installed = self.state.installed_application(app_id)
        if not installed:
            return
        self.hooks.run(
            app_id,
            "post_domain",
            version=installed.version,
            app_dir=Path(self.config["local_root"]) / app_id,
            storage_paths=dict(installed.storage_paths),
            timeout=300,
        )

    def _remove_stale_proxy_hosts(
        self,
        npm: NpmClient,
        desired_apps: set[str],
        managed: dict[str, JsonObject],
        existing_by_id: dict[int, JsonObject],
        journal: list[_ProxyMutation],
    ) -> None:
        for app_id, item in managed.items():
            if app_id in desired_apps:
                continue
            remote_id = int(item.get("remote_id") or 0)
            if remote_id:
                previous = existing_by_id.get(remote_id)
                if previous is None:
                    raise ConflictError(f"El Proxy Host gestionado de {app_id} ya no existe en NPM")
                npm.delete_proxy_host(remote_id)
                journal.append(_ProxyMutation("delete", app_id, remote_id, deepcopy(previous)))
            self.state.remove_managed_proxy(app_id)

    def _apply_proxy_hosts(
        self, npm: NpmClient, certificate_id: int, journal: list[_ProxyMutation] | None = None
    ) -> None:
        mutations = journal if journal is not None else []
        assigned = self._assigned_proxy_domains()
        existing_by_domain, existing_by_id = self._index_proxy_hosts(npm.list_proxy_hosts())
        managed = {
            record.app_id: record.to_mapping()
            for record in self.state.managed_proxy_host_records()
        }
        base_domain = str(self.config["duckdns"].get("base_domain", ""))
        desired_apps: set[str] = set()

        for domain, app_id in assigned.items():
            settings = self.config["apps"][app_id]
            request = self._proxy_request(app_id, settings, certificate_id, base_domain)
            remote_id = self._reconcile_proxy_host(
                npm,
                app_id,
                request,
                existing_by_domain,
                existing_by_id,
                managed,
                mutations,
            )
            desired_apps.add(app_id)
            self.state.set_managed_proxy(
                app_id,
                domain,
                remote_id,
                request.certificate_id or None,
            )
            self._run_post_domain_hook(app_id)

        self._remove_stale_proxy_hosts(npm, desired_apps, managed, existing_by_id, mutations)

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
            rows.append(
                f"| {module.name} | `https://{domain}` | {access} | `{module.proxy.host}:{module.proxy.port}` |"
            )
            app_dir = root / app_id
            app_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(
                app_dir / "PROXY-HOSTS.md",
                f"# {module.name}\n\n"
                f"- Dominio: `{domain}`\n"
                f"- Acceso: `{access}`\n"
                f"- Scheme: `{module.proxy.scheme}`\n"
                f"- Forward Hostname/IP: `{module.proxy.host}`\n"
                f"- Forward Port: `{module.proxy.port}`\n"
                f"- WebSockets: `{str(module.proxy.websocket).lower()}`\n"
                f"- Registro Pi-hole: `{self.config['network'].get('server_ip', '')} {domain}`\n",
                mode=0o600,
            )
        report = root / "CONFIGURACION-DOMINIOS.md"
        atomic_write_text(report, "\n".join(rows) + "\n", mode=0o600)
