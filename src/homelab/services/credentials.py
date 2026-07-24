from __future__ import annotations

import grp
import os
import pwd
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from ..catalog import Catalog
from ..config import validate_config
from ..db import StateStore
from .secrets import SecretStore


class CredentialExporter:
    def __init__(
        self,
        path: Path,
        user: str,
        config: dict[str, Any],
        catalog: Catalog,
        state: StateStore,
        secrets: SecretStore,
    ) -> None:
        self.path = path
        self.user = user
        self.config = config
        self.catalog = catalog
        self.state = state
        self.secrets = secrets

    def _config_value(self, dotted: str, default: str = "") -> str:
        current: Any = self.config
        for part in dotted.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return str(current) if current is not None else default

    def _url(self, app_id: str) -> str:
        module = self.catalog.get(app_id)
        app_config = self.config.get("apps", {}).get(app_id, {})
        domain = str(app_config.get("domain", ""))
        access_mode = str(app_config.get("access", "none"))
        if domain and access_mode != "none":
            return f"https://{domain}"
        access_definition = getattr(module, "access", {"protocol": "http", "direct_port": None})
        direct_port = access_definition.get("direct_port")
        if isinstance(direct_port, int):
            protocol = str(access_definition.get("protocol", "http"))
            ip = self.config["network"].get("server_ip", "IP_DEL_SERVIDOR")
            return f"{protocol}://{ip}:{direct_port}"
        return "Configura un dominio o consulta el README de la aplicación"

    def _field_value(self, field: dict[str, Any], secrets: dict[str, str]) -> str:
        source = str(field.get("source", "literal"))
        key = str(field.get("key", ""))
        default = str(field.get("default", ""))
        fallback_config = str(field.get("fallback_config", ""))
        if source == "secret":
            value = str(secrets.get(key, ""))
            if value:
                return value
            if fallback_config:
                fallback = self._config_value(fallback_config)
                if fallback:
                    return fallback
            return default or "no disponible"
        if source == "config":
            return self._config_value(key, default or "no disponible")
        return key or default

    def render(self) -> str:
        lines = [
            "CREDENCIALES DEL HOMELAB",
            f"Generado: {datetime.now().astimezone().isoformat()}",
            f"Servidor: {self.config['network'].get('server_ip', '')}",
            "",
        ]
        applications = self.state.applications()
        ordered = sorted(
            applications.items(),
            key=lambda item: self.catalog.get(item[0]).order if item[0] in self.catalog.modules else 9999,
        )
        for app_id, installed in ordered:
            if not installed or app_id not in self.catalog.modules:
                continue
            module = self.catalog.get(app_id)
            declaration = getattr(
                module,
                "credentials",
                {
                    "mode": "onboarding" if app_id == "immich" else "none",
                    "fields": (
                        [{"label": "Contraseña propuesta", "source": "secret", "key": "IMMICH_ADMIN_PASSWORD"}]
                        if app_id == "immich"
                        else []
                    ),
                    "onboarding_note": "",
                },
            )
            values = self.secrets.read(app_id)
            lines.extend(
                [
                    f"=== {module.name} ===",
                    f"Versión: {installed['version']}",
                    f"URL: {self._url(app_id)}",
                ]
            )
            for field in declaration.get("fields", []):
                if isinstance(field, dict):
                    lines.append(f"{field.get('label', 'Dato')}: {self._field_value(field, values)}")
            note = str(declaration.get("onboarding_note", "")).strip()
            if note:
                lines.append(f"Nota: {note}")
            if declaration.get("mode") == "none" and not declaration.get("fields") and not note:
                lines.append("Esta aplicación no genera credenciales propias.")
            lines.append("")
        lines.extend(
            [
                "NOTAS:",
                "- Este fichero solo incluye los campos declarados por cada módulo.",
                "- No contiene contraseñas internas de bases de datos ni tokens de infraestructura.",
                "- Guarda estas credenciales en un gestor de contraseñas.",
            ]
        )
        return "\n".join(lines) + "\n"

    def write(self) -> None:
        validate_config(self.config)
        account = pwd.getpwnam(self.user)
        group_name = grp.getgrgid(account.pw_gid).gr_name
        writable_parent = self.path.parent.exists() and os.access(self.path.parent, os.W_OK)
        temp_dir = self.path.parent if writable_parent else Path(tempfile.gettempdir())
        temp_dir.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".credenciales.", dir=temp_dir)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self.render())
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp, 0o600)
            if writable_parent:
                os.replace(temp, self.path)
                os.chown(self.path, account.pw_uid, account.pw_gid)
            else:
                subprocess.run(
                    ["sudo", "install", "-m", "0600", "-o", self.user, "-g", group_name, str(temp), str(self.path)],
                    check=True,
                )
        finally:
            temp.unlink(missing_ok=True)
