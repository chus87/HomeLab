from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from homelab.catalog import Catalog
from homelab.config import default_config
from homelab.context import AppContext
from homelab.operations.hooks import HookExecutor
from homelab.runner import CommandRunner


def main() -> int:
    app_id = sys.argv[1]
    mode = sys.argv[2]
    with tempfile.TemporaryDirectory(prefix="homelab-module-") as temp:
        base = Path(temp)
        home = base / "home"
        os.environ.update({
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_STATE_HOME": str(home / ".state"),
            "XDG_CACHE_HOME": str(home / ".cache"),
        })
        context = AppContext.build(ROOT)
        context.paths.prepare()
        catalog = Catalog(ROOT / "apps").load()
        module = catalog.get(app_id)
        config = default_config("tester", home)
        config["local_root"] = str(base / "dockers")
        config["admin"] = {"user": "admin", "email": "admin@example.test"}
        config["network"]["server_ip"] = "192.168.1.50"
        config["apps"][app_id] = {
            "selected": True,
            "version": module.versions.recommended,
            "domain": f"{app_id}.example.test",
            "access": "lan",
            "uses_nas": mode == "hybrid",
            "storage_paths": {},
        }
        nas_root = base / "nas/dockers"
        if mode == "hybrid":
            config["storage"].update({"mode": "hybrid", "active_backend": "nas", "pinned": True, "nas_mount": str(base / "nas"), "nas_root": str(nas_root), "backup_root": str(nas_root / "backups")})
        else:
            config["storage"].update({"mode": "local", "active_backend": "local", "pinned": True, "nas_mount": "", "nas_root": "", "backup_root": str(base / "dockers/backups")})
        app_dir = base / "dockers" / app_id
        app_dir.mkdir(parents=True)
        (app_dir / "compose.yaml").write_bytes(module.compose_file.read_bytes())
        storage_paths: dict[str, str] = {}
        for resource in module.storage:
            if mode == "hybrid" and resource.preferred == "nas" and resource.network_allowed and resource.nas:
                path = nas_root / resource.nas
            else:
                path = base / "dockers" / app_id / "data" / resource.local
            path.mkdir(parents=True, exist_ok=True)
            storage_paths[resource.id] = str(path)
        hooks = HookExecutor(context, config, catalog, CommandRunner(), None)
        hooks.run(app_id, "configure", version=module.versions.recommended, app_dir=app_dir, storage_paths=storage_paths)
        env_file = app_dir / ".env"
        if not env_file.exists():
            raise SystemExit(f"{app_id}: configure no generó .env")
        env: dict[str, str] = {}
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            parsed = shlex.split(value, comments=False, posix=True)
            env[key] = parsed[0] if parsed else ""
        env.update({"TZ": "Europe/Madrid", "PROXY_NETWORK": "proxy", "PROXY_NETWORK_NAME": "proxy"})
        compose = (app_dir / "compose.yaml").read_text(encoding="utf-8")
        pattern = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::([-+?])([^}]*))?\}")
        def replace(match: re.Match[str]) -> str:
            key, op, arg = match.group(1), match.group(2), match.group(3) or ""
            value = env.get(key, "")
            if value:
                return value
            if op == "-": return arg
            if op == "+": return arg if key in env else ""
            if op == "?": raise SystemExit(f"Variable requerida ausente: {key}")
            return ""
        rendered = pattern.sub(replace, compose)
        data = yaml.safe_load(rendered)
        assert isinstance(data, dict) and isinstance(data.get("services"), dict)
        compose_checked = False
        if shutil.which("docker"):
            version = subprocess.run(
                ["docker", "compose", "version"],
                text=True,
                capture_output=True,
                check=False,
            )
            if version.returncode == 0:
                compose_env = os.environ.copy()
                compose_env.update(env)
                result = subprocess.run(
                    ["docker", "compose", "--env-file", str(env_file), "-f", str(app_dir / "compose.yaml"), "config", "--quiet"],
                    cwd=app_dir,
                    env=compose_env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if result.returncode != 0:
                    raise SystemExit(f"{app_id}: docker compose config falló: {result.stderr.strip()}")
                compose_checked = True
        allowed = [str(base / "dockers" / app_id / "data")]
        if mode == "hybrid": allowed.append(str(nas_root))
        for path in storage_paths.values():
            assert any(path.startswith(prefix) for prefix in allowed), path
        print(f"{app_id} ({mode}): simulación correcta" + (" + docker compose config" if compose_checked else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
