from __future__ import annotations

import json
import time
from pathlib import Path

from ..catalog import Catalog
from ..context import AppContext
from ..errors import CommandError, ValidationError
from ..runner import CommandRunner
from ..types import JsonObject


class HookExecutor:
    def __init__(self, context: AppContext, config: JsonObject, catalog: Catalog, runner: CommandRunner, logger=None) -> None:
        self.context = context
        self.config = config
        self.catalog = catalog
        self.runner = runner
        self.logger = logger

    def environment(
        self,
        app_id: str,
        *,
        version: str,
        app_dir: Path,
        storage_paths: dict[str, str],
        backup_tmp: Path | None = None,
        restore_source: Path | None = None,
        restore_snapshot_root: Path | None = None,
        backup_external_file: Path | None = None,
        config_override: JsonObject | None = None,
    ) -> dict[str, str]:
        config = config_override if config_override is not None else self.config
        module = self.catalog.get(app_id)
        app_config = config.get("apps", {}).get(app_id, {})
        features = app_config.get("features", [])
        supported_features = set(module.security.optional_features)
        unknown_features = set(features) - supported_features
        if unknown_features:
            raise ValidationError(
                f"{app_id}: funciones de seguridad no soportadas: {', '.join(sorted(unknown_features))}"
            )
        environment = self.context.hook_environment()
        environment.update(
            {
                "APP_ID": app_id,
                "APP_DIR": str(app_dir),
                "APP_VERSION": version,
                "APP_DOMAIN": str(app_config.get("domain", "")),
                "APP_ACCESS": str(app_config.get("access", module.proxy.default_access if module.proxy.enabled else "none")),
                "HOMELAB_APP_ID": app_id,
                "HOMELAB_APP_DIR": str(app_dir),
                "HOMELAB_APP_VERSION": version,
                "HOMELAB_APP_DOMAIN": str(app_config.get("domain", "")),
                "HOMELAB_APP_ACCESS": str(app_config.get("access", "none")),
                "HOMELAB_APP_FEATURES_JSON": json.dumps(app_config.get("features", []), sort_keys=True),
                "HOMELAB_ADMIN_USER": str(config["admin"]["user"]),
                "HOMELAB_ADMIN_EMAIL": str(config["admin"]["email"]),
                "HOMELAB_TIMEZONE": str(config["timezone"]),
                "HOMELAB_SERVER_IP": str(config["network"]["server_ip"]),
                "HOMELAB_PROXY_NETWORK": str(config["network"]["proxy_name"]),
                "HOMELAB_BACKUP_ROOT": str(config["storage"]["backup_root"]),
                "HOMELAB_STORAGE_MODE": str(config["storage"]["mode"]),
                "HOMELAB_STORAGE_BACKEND": str(config["storage"]["active_backend"]),
                "HOMELAB_APP_STORAGE_JSON": json.dumps(storage_paths, sort_keys=True),
            }
        )
        for resource in module.storage:
            environment[f"STORAGE_{resource.env}"] = storage_paths[resource.id]
        if backup_tmp:
            environment["BACKUP_TMP"] = str(backup_tmp)
        if backup_external_file:
            environment["BACKUP_EXTERNAL_FILE"] = str(backup_external_file)
        if restore_source:
            environment["RESTORE_SOURCE"] = str(restore_source)
        if restore_snapshot_root:
            environment["RESTORE_SNAPSHOT_ROOT"] = str(restore_snapshot_root)
        environment["HOMELAB_BACKUP_BACKEND"] = str(config["backup"]["backend"])
        return environment

    def run(
        self,
        app_id: str,
        hook: str,
        *,
        version: str,
        app_dir: Path,
        storage_paths: dict[str, str],
        timeout: float = 1800,
        backup_tmp: Path | None = None,
        restore_source: Path | None = None,
        restore_snapshot_root: Path | None = None,
        backup_external_file: Path | None = None,
        config_override: JsonObject | None = None,
    ) -> None:
        path = self.catalog.get(app_id).hooks.get(hook)
        if path is None:
            return
        environment = self.environment(
            app_id,
            version=version,
            app_dir=app_dir,
            storage_paths=storage_paths,
            backup_tmp=backup_tmp,
            restore_source=restore_source,
            restore_snapshot_root=restore_snapshot_root,
            backup_external_file=backup_external_file,
            config_override=config_override,
        )
        attempt = 1
        while True:
            result = self.runner.run(
                [str(path)],
                env=environment,
                inherit_environment=False,
                timeout=timeout,
                check=False,
                capture=True,
            )
            if result.returncode in {0, 10}:
                return
            if result.returncode == 20 and attempt < 3:
                time.sleep(attempt * 5)
                attempt += 1
                continue
            raise CommandError(f"{app_id}/{hook} terminó con código {result.returncode}: {result.stderr.strip()}", retryable=result.returncode == 20)
