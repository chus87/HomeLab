#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from homelab.command_registry import render_command_reference


def load_active_modules() -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
    modules: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for manifest_path in sorted((ROOT / "apps").glob("*/app.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("status") != "active":
            continue
        versions = json.loads(
            (manifest_path.parent / "versions.json").read_text(encoding="utf-8")
        )
        modules.append((int(manifest.get("order", 9999)), manifest, versions))
    return sorted(modules, key=lambda item: (item[0], item[1]["name"].lower()))


def proxy_description(manifest: dict[str, Any]) -> str:
    proxy = manifest["proxy"]
    if not proxy["enabled"]:
        return "No usa Proxy Host."
    scheme = proxy.get("scheme", "http")
    return (
        f"`{scheme}://{proxy['host']}:{proxy['port']}`; "
        f"acceso propuesto `{proxy['default_access']}`."
    )


def render_catalog(
    modules: list[tuple[int, dict[str, Any], dict[str, Any]]],
) -> str:
    output = [
        "# Catálogo de aplicaciones",
        "",
        "> Documento generado automáticamente con `nidoops docs`. No lo edites a mano.",
        "",
        "| Aplicación | Categoría | Recomendada | Proxy | Red host | Backup | NAS preferido |",
        "|---|---|---:|---|---|---|---|",
    ]

    for _, manifest, versions in modules:
        nas = ", ".join(
            item["id"]
            for item in manifest["storage"]
            if item["preferred"] == "nas"
        ) or "—"
        output.append(
            f"| [{manifest['name']}](../apps/{manifest['id']}/README.md) | "
            f"{manifest['category']} | `{versions['recommended']}` | "
            f"{'sí' if manifest['capabilities']['proxy'] else 'no'} | "
            f"{'sí' if manifest['capabilities']['host_network'] else 'no'} | "
            f"{'sí' if manifest['backup']['supported'] else 'no'} | {nas} |"
        )

    output.extend(["", "## Fichas", ""])
    for _, manifest, versions in modules:
        dependencies = ", ".join(
            f"`{dependency}`"
            for dependency in manifest["dependencies"]["required"]
        ) or "ninguna"
        ports = ", ".join(
            f"`{item['protocol']}/{item['port']}`"
            for item in manifest["host_ports"]
        ) or "ninguno"
        local_items = [
            item["id"]
            for item in manifest["storage"]
            if item["preferred"] == "local"
        ]
        nas_items = [
            item["id"]
            for item in manifest["storage"]
            if item["preferred"] == "nas"
        ]

        output.extend(
            [
                f"### {manifest['name']}",
                "",
                manifest["description"] + ".",
                "",
                f"- **ID:** `{manifest['id']}`",
                f"- **Versión recomendada:** `{versions['recommended']}`",
                f"- **Dependencias obligatorias:** {dependencies}",
                f"- **Puertos del host:** {ports}",
                f"- **Proxy:** {proxy_description(manifest)}",
                "- **Datos preferentemente locales:** "
                + (", ".join(local_items) if local_items else "ninguno"),
                "- **Datos preferentemente en NAS:** "
                + (", ".join(nas_items) if nas_items else "ninguno"),
                "- **Backup:** "
                + ("sí" if manifest["backup"]["supported"] else "no")
                + f"; consistencia `{manifest['backup']['consistency']}`",
                "- **Restauración automática:** "
                + ("sí" if manifest["restore"]["supported"] else "no"),
                "- **Imágenes:**",
            ]
        )
        output.extend(
            f"  - `{image['reference']}`" for image in versions["images"]
        )
        output.append("")

    output.extend(["## Orden de instalación", ""])
    for index, (_, manifest, _) in enumerate(modules, 1):
        dependencies = ", ".join(manifest["dependencies"]["required"]) or "ninguna"
        output.append(
            f"{index}. **{manifest['name']}** (`{manifest['id']}`), "
            f"dependencias: {dependencies}."
        )
    return "\n".join(output) + "\n"


def main() -> int:
    destinations = {
        ROOT / "docs" / "APPLICATIONS.md": render_catalog(load_active_modules()),
        ROOT / "docs" / "COMMAND-REFERENCE.md": render_command_reference(),
    }
    for destination, content in destinations.items():
        destination.write_text(content, encoding="utf-8")
        print(destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
