from __future__ import annotations

import grp
import os
import pwd
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from ..atomic import atomic_write_text
from ..catalog import Catalog
from ..config import validate_config
from ..db import StateStore
from ..models import CredentialFieldDefinition
from ..types import JsonObject, JsonValue
from .secrets import SecretStore


class CredentialExporter:
    def __init__(
        self,
        path: Path,
        user: str,
        config: JsonObject,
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
        current: JsonValue = self.config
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
        direct_port = module.access.direct_port
        if direct_port is not None:
            protocol = module.access.protocol
            ip = self.config["network"].get("server_ip", "IP_DEL_SERVIDOR")
            return f"{protocol}://{ip}:{direct_port}"
        return "Configura un dominio o consulta el README de la aplicación"

    def _field_value(
        self, field: CredentialFieldDefinition, secrets: dict[str, str]
    ) -> str:
        if field.source == "secret":
            value = secrets.get(field.key, "")
            if value:
                return value
            if field.fallback_config:
                fallback = self._config_value(field.fallback_config)
                if fallback:
                    return fallback
            return field.default or "no disponible"
        if field.source == "config":
            return self._config_value(field.key, field.default or "no disponible")
        return field.key or field.default

    def render(self) -> str:
        lines = [
            "CREDENCIALES DEL HOMELAB",
            f"Generado: {datetime.now().astimezone().isoformat()}",
            f"Servidor: {self.config['network'].get('server_ip', '')}",
            "",
        ]
        applications = self.state.installed_applications()
        ordered = sorted(
            applications,
            key=lambda item: self.catalog.get(item.app_id).order if item.app_id in self.catalog.modules else 9999,
        )
        for installed in ordered:
            app_id = installed.app_id
            if app_id not in self.catalog.modules:
                continue
            module = self.catalog.get(app_id)
            declaration = module.credentials
            values = self.secrets.read(app_id)
            lines.extend(
                [
                    f"=== {module.name} ===",
                    f"Versión: {installed.version}",
                    f"URL: {self._url(app_id)}",
                ]
            )
            for field in declaration.fields:
                lines.append(f"{field.label}: {self._field_value(field, values)}")
            note = declaration.onboarding_note.strip()
            if note:
                lines.append(f"Nota: {note}")
            if declaration.mode == "none" and not declaration.fields and not note:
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
        content = self.render()
        if writable_parent:
            atomic_write_text(self.path, content, mode=0o600)
            os.chown(self.path, account.pw_uid, account.pw_gid)
            return

        temp_dir = Path(tempfile.gettempdir())
        fd, temp_name = tempfile.mkstemp(prefix=".credenciales.", dir=temp_dir)
        os.close(fd)
        temp = Path(temp_name)
        try:
            atomic_write_text(temp, content, mode=0o600)
            subprocess.run(
                [
                    "sudo",
                    "install",
                    "-m",
                    "0600",
                    "-o",
                    self.user,
                    "-g",
                    group_name,
                    str(temp),
                    str(self.path),
                ],
                check=True,
            )
        finally:
            temp.unlink(missing_ok=True)
