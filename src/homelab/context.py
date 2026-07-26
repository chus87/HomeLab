from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .paths import RuntimePaths


@dataclass(frozen=True, slots=True)
class AppContext:
    paths: RuntimePaths
    dry_run: bool = False
    non_interactive: bool = False
    assume_yes: bool = False
    output_json: bool = False
    output_json_lines: bool = False
    allow_insecure_permissions: bool = False
    verbose: bool = False

    @property
    def source_root(self) -> Path:
        return self.paths.source_root

    @classmethod
    def build(
        cls,
        source_root: Path,
        *,
        config_override: str | None = None,
        dry_run: bool = False,
        non_interactive: bool = False,
        assume_yes: bool = False,
        output_json: bool = False,
        output_json_lines: bool = False,
        allow_insecure_permissions: bool = False,
        verbose: bool = False,
    ) -> "AppContext":
        paths = RuntimePaths.build(source_root, config_override)
        return cls(
            paths=paths,
            dry_run=dry_run,
            non_interactive=non_interactive,
            assume_yes=assume_yes,
            output_json=output_json,
            output_json_lines=output_json_lines,
            allow_insecure_permissions=allow_insecure_permissions,
            verbose=verbose,
        )

    def hook_environment(self) -> dict[str, str]:
        return {
            "HOMELAB_ROOT": str(self.source_root),
            "HOMELAB_LIB_DIR": str(self.source_root / "lib"),
            "HOMELAB_CONFIG_FILE": str(self.paths.config_file),
            "HOMELAB_STATE_DB": str(self.paths.state_db),
            "HOMELAB_LOCK_FILE": str(self.paths.versions_lock),
            "HOMELAB_SECRETS_DIR": str(self.paths.secrets_dir),
            "HOMELAB_DRY_RUN": "1" if self.dry_run else "0",
            "HOMELAB_ALLOW_INSECURE_PERMISSIONS": "1" if self.allow_insecure_permissions else "0",
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.paths.home),
            "USER": self.paths.user,
            "LANG": os.environ.get("LANG", "C.UTF-8"),
        }
