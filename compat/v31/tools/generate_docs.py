#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
rows = []
for manifest_path in sorted((ROOT / "apps").glob("*/app.json")):
    app = json.loads(manifest_path.read_text(encoding="utf-8"))
    versions = json.loads((manifest_path.parent / "versions.json").read_text(encoding="utf-8"))
    if app.get("status") != "active":
        continue
    rows.append((app.get("order", 9999), app, versions))
rows.sort(key=lambda x: (x[0], x[1]["name"].lower()))

out = [
    "# Catálogo de aplicaciones",
    "",
    "> Documento generado automáticamente con `./homelab.sh docs`. No lo edites a mano.",
    "",
    "| Aplicación | Categoría | Recomendada | Proxy | Red host | Backup | NAS preferido |",
    "|---|---|---:|---|---|---|---|",
]
for _, app, versions in rows:
    nas = ", ".join(x["id"] for x in app["storage"] if x["preferred"] == "nas") or "—"
    out.append(
        f"| [{app['name']}](../apps/{app['id']}/README.md) | {app['category']} | "
        f"`{versions['recommended']}` | {'sí' if app['capabilities']['proxy'] else 'no'} | "
        f"{'sí' if app['capabilities']['host_network'] else 'no'} | "
        f"{'sí' if app['backup']['supported'] else 'no'} | {nas} |"
    )

out += ["", "## Fichas", ""]
for _, app, versions in rows:
    deps = ", ".join(f"`{x}`" for x in app["dependencies"]["required"]) or "ninguna"
    ports = ", ".join(f"`{x['protocol']}/{x['port']}`" for x in app["host_ports"]) or "ninguno"
    proxy = "No usa Proxy Host."
    if app["proxy"]["enabled"]:
        proxy = (
            f"`{app['proxy']['scheme'] if 'scheme' in app['proxy'] else 'http'}://"
            f"{app['proxy']['host']}:{app['proxy']['port']}`; acceso propuesto "
            f"`{app['proxy']['default_access']}`."
        )
    local_items = [x["id"] for x in app["storage"] if x["preferred"] == "local"]
    nas_items = [x["id"] for x in app["storage"] if x["preferred"] == "nas"]
    images = [x["reference"] for x in versions["images"]]
    out += [
        f"### {app['name']}",
        "",
        app["description"] + ".",
        "",
        f"- **ID:** `{app['id']}`",
        f"- **Versión recomendada:** `{versions['recommended']}`",
        f"- **Dependencias obligatorias:** {deps}",
        f"- **Puertos del host:** {ports}",
        f"- **Proxy:** {proxy}",
        f"- **Datos preferentemente locales:** {', '.join(local_items) if local_items else 'ninguno'}",
        f"- **Datos preferentemente en NAS:** {', '.join(nas_items) if nas_items else 'ninguno'}",
        f"- **Backup:** {'sí' if app['backup']['supported'] else 'no'}; consistencia `{app['backup']['consistency']}`",
        f"- **Restauración automática:** {'sí' if app['restore']['supported'] else 'no'}",
        "- **Imágenes:**",
    ]
    out += [f"  - `{image}`" for image in images]
    out += [""]

out += ["## Orden de instalación", ""]
for i, (_, app, _) in enumerate(rows, 1):
    deps = ", ".join(app["dependencies"]["required"]) or "ninguna"
    out.append(f"{i}. **{app['name']}** (`{app['id']}`), dependencias: {deps}.")

(ROOT / "docs" / "APPLICATIONS.md").write_text("\n".join(out) + "\n", encoding="utf-8")
print(ROOT / "docs" / "APPLICATIONS.md")
