from __future__ import annotations

from pathlib import Path

from ...atomic import atomic_write_bytes, atomic_write_text
from ...catalog import Catalog
from ...errors import ConflictError
from ...types import JsonObject


def docs_snapshot(config: JsonObject, catalog: Catalog) -> dict[Path, bytes | None]:
    root = Path(config["local_root"])
    paths = [root / "CONFIGURACION-DOMINIOS.md"]
    paths.extend(root / app_id / "PROXY-HOSTS.md" for app_id in catalog.modules)
    snapshot: dict[Path, bytes | None] = {}
    for path in paths:
        if path.is_symlink():
            raise ConflictError(f"Se rechaza el documento enlazado {path}")
        snapshot[path] = path.read_bytes() if path.is_file() else None
    return snapshot


def restore_docs(snapshot: dict[Path, bytes | None]) -> None:
    for path, content in snapshot.items():
        if path.is_symlink():
            raise ConflictError(f"Se rechaza restaurar sobre un enlace simbólico: {path}")
        if content is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(path, content, mode=0o600)


def write_domain_docs(config: JsonObject, catalog: Catalog) -> None:
    root = Path(config["local_root"])
    rows = [
        "# Configuración de dominios",
        "",
        f"IP LAN: `{config['network'].get('server_ip', '')}`",
        "",
        "| Aplicación | Dominio | Acceso | Destino |",
        "|---|---|---|---|",
    ]
    for app_id, item in config.get("apps", {}).items():
        if app_id not in catalog.modules or not item.get("selected"):
            continue
        module = catalog.get(app_id)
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
            f"- Registro Pi-hole: `{config['network'].get('server_ip', '')} {domain}`\n",
            mode=0o600,
        )
    atomic_write_text(root / "CONFIGURACION-DOMINIOS.md", "\n".join(rows) + "\n", mode=0o600)
