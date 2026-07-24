#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Completar una plantilla de módulo")
    parser.add_argument("target", type=Path)
    parser.add_argument("app_id")
    parser.add_argument("--name")
    parser.add_argument("--description")
    parser.add_argument("--category", default="other")
    parser.add_argument("--homepage", default="https://example.invalid/")
    parser.add_argument("--image")
    parser.add_argument("--port", type=int)
    parser.add_argument("--repository", default="")
    parser.add_argument("--provider", choices=["static", "github_release", "github_tag"], default="static")
    parser.add_argument("--recommended", default="0.1.0")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    target = args.target
    app_id = args.app_id
    app_name = args.name or app_id.replace("-", " ").title()
    app_env = app_id.upper().replace("-", "_")
    tokens = {
        "__APP_ID__": app_id,
        "__APP_NAME__": app_name,
        "__APP_ENV__": app_env,
    }

    for path in target.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for old, new in tokens.items():
            text = text.replace(old, new)
        if args.port is not None and path.name == "compose.yaml":
            text = re.sub(r'(?m)(expose:\s*\n\s*-\s*)"8080"', rf'\g<1>"{args.port}"', text)
        path.write_text(text, encoding="utf-8")

    manifest_path = target / "app.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(
        {
            "id": app_id,
            "name": app_name,
            "description": args.description or f"Módulo borrador para {app_name}",
            "category": args.category,
            "homepage": args.homepage,
        }
    )
    if args.port is not None and manifest.get("proxy", {}).get("enabled"):
        manifest["proxy"]["port"] = args.port
        if manifest.get("capabilities", {}).get("host_network"):
            manifest["host_ports"] = [{"protocol": "tcp", "port": args.port, "scope": "lan"}]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    versions_path = target / "versions.json"
    versions = json.loads(versions_path.read_text(encoding="utf-8"))
    versions["recommended"] = args.recommended
    versions["provider"].update(
        {
            "type": args.provider,
            "repository": args.repository,
            "channel": "stable",
            "include_prereleases": False,
        }
    )
    if args.image:
        versions["images"][0]["reference"] = args.image
        versions["images"][0]["versioned"] = "{version}" in args.image
    versions_path.write_text(json.dumps(versions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    readme = target / "README.md"
    readme.write_text(
        f"# {app_name}\n\n"
        f"{manifest['description']}.\n\n"
        "## Estado\n\n"
        "Este módulo es un borrador generado por `homelab scaffold`. Completa el Compose, "
        "almacenamiento, hooks, backup y documentación antes de cambiar `status` a `active`.\n\n"
        "## Validación\n\n"
        f"```bash\nhomelab validate-app {app_id}\n"
        f"homelab test-app {app_id} local\n"
        f"homelab test-app {app_id} hybrid\n```\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
