from __future__ import annotations

import argparse
from pathlib import Path

from ..errors import ValidationError
from ..importer import (
    AccessMode,
    ComposeAnalysis,
    DecisionAction,
    ImportRequest,
    RiskLevel,
    StoragePreference,
)
from ..prompts import default_prompt
from ..runtime import Runtime


def _pairs(values: list[str], *, label: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in values:
        key, separator, value = raw.partition("=")
        if not separator or not key.strip() or not value.strip():
            raise ValidationError(f"{label} debe usar el formato NOMBRE=VALOR: {raw}")
        result[key.strip()] = value.strip()
    return result


def _review(runtime: Runtime, analysis: ComposeAnalysis) -> None:
    runtime.ui.header("Resultado del estudio previo")
    runtime.ui.info(
        f"He revisado {len(analysis.services)} servicios, {len(analysis.storage)} rutas persistentes "
        f"y {len(analysis.ports)} puertos."
    )
    if analysis.environment_files:
        runtime.ui.info(
            "La aplicación utiliza ficheros de entorno o configuración. "
            "Te pediré que los dejes en una carpeta segura antes de continuar."
        )
    if analysis.findings:
        labels = {
            RiskLevel.INFO: "Información",
            RiskLevel.WARNING: "Tú decides",
            RiskLevel.BLOCKER: "No puedo continuar",
        }
        runtime.ui.table(
            ["Nivel", "Código", "Qué he encontrado"],
            ((labels[item.level], item.code, item.title) for item in analysis.findings),
        )
    if analysis.blockers:
        runtime.ui.warning("El Compose está incompleto o dañado. No he escrito ni ejecutado nada.")
    else:
        runtime.ui.ok("El archivo se puede estudiar. Ahora revisaremos juntos las decisiones especiales.")


def _request(args: argparse.Namespace) -> ImportRequest:
    raw_storage = _pairs(getattr(args, "import_storage", []), label="--storage")
    storage: dict[str, StoragePreference] = {}
    for resource_id, value in raw_storage.items():
        try:
            storage[resource_id] = StoragePreference(value)
        except ValueError as exc:
            raise ValidationError(f"{resource_id}: el destino debe ser local o nas") from exc
    raw_actions = _pairs(getattr(args, "import_risk_action", []), label="--risk-action")
    actions: dict[str, DecisionAction] = {}
    for key, value in raw_actions.items():
        try:
            actions[key] = DecisionAction(value)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in DecisionAction)
            raise ValidationError(f"{key}: acción no válida. Opciones: {allowed}") from exc
    files_dir = getattr(args, "import_files_dir", None)
    return ImportRequest(
        source=args.source,
        app_id=getattr(args, "import_app_id", None) or "",
        name=getattr(args, "import_name", None) or "",
        description=getattr(args, "import_description", None) or "",
        category=getattr(args, "import_category", "other"),
        homepage=getattr(args, "import_homepage", None) or "",
        access=AccessMode(args.import_access) if getattr(args, "import_access", None) else None,
        proxy_service=getattr(args, "import_proxy_service", None) or "",
        proxy_port=getattr(args, "import_proxy_port", None) or 0,
        storage=storage,
        variables=_pairs(getattr(args, "import_value", []), label="--value"),
        image_tags=_pairs(getattr(args, "import_image_tag", []), label="--image-tag"),
        accepted_risks=frozenset(getattr(args, "import_accept_risk", [])),
        keep_ports=frozenset(getattr(args, "import_keep_port", [])),
        activate=bool(getattr(args, "import_activate", False)),
        allow_http=bool(getattr(args, "import_allow_http", False)),
        maximum_bytes=int(getattr(args, "import_max_bytes", 2 * 1024 * 1024)),
        overrides=tuple(getattr(args, "import_overrides", [])),
        profiles=frozenset(getattr(args, "import_profiles", [])),
        files_dir=Path(files_dir).expanduser() if files_dir else None,
        risk_actions=actions,
        risk_reasons=_pairs(getattr(args, "import_risk_reason", []), label="--risk-reason"),
        session_id=getattr(args, "import_session", None) or "",
        resume=bool(getattr(args, "import_resume", False)),
        refresh=bool(getattr(args, "import_refresh", False)),
        use_cache=not bool(getattr(args, "import_no_cache", False)),
    )


def cmd_import_compose(runtime: Runtime, args: argparse.Namespace) -> int:
    runtime.ui.header("Incorporar una aplicación externa")
    runtime.ui.info(
        "Primero estudiaré los archivos sin iniciar contenedores. Después te explicaré cada decisión "
        "con palabras sencillas y prepararé un borrador revisable."
    )
    request = _request(args)
    prompt = default_prompt(non_interactive=runtime.context.non_interactive, assume_yes=runtime.context.assume_yes)
    result = runtime.application.import_compose.execute(
        request,
        prompt=prompt,
        notify=runtime.ui.info,
        review=lambda analysis: _review(runtime, analysis),
        dry_run=runtime.context.dry_run,
    )
    if runtime.context.output_json or runtime.context.output_json_lines:
        runtime.ui.json(result.to_mapping())
    elif runtime.context.dry_run:
        runtime.ui.ok("El estudio ha terminado. Como elegiste --dry-run, no he escrito ningún archivo.")
    else:
        runtime.ui.ok(f"He preparado el módulo en {result.module_path}.")
        runtime.ui.info(
            "No se ha instalado ningún contenedor. Revisa IMPORT_REPORT.md, deja los .env solicitados "
            "en la carpeta indicada y valida el módulo antes de activarlo."
        )
    return 0


def cmd_refresh_compose(runtime: Runtime, args: argparse.Namespace) -> int:
    runtime.ui.header("Revisar una nueva versión de una aplicación importada")
    request = _request(args)
    prompt = default_prompt(non_interactive=runtime.context.non_interactive, assume_yes=runtime.context.assume_yes)
    result = runtime.application.import_compose.refresh(
        args.refresh_app_id,
        request,
        prompt=prompt,
        notify=runtime.ui.info,
        review=lambda analysis: _review(runtime, analysis),
        dry_run=runtime.context.dry_run,
    )
    if runtime.context.output_json or runtime.context.output_json_lines:
        runtime.ui.json(result.to_mapping())
    else:
        runtime.ui.info(f"He encontrado {len(result.changes)} cambios respecto a la importación anterior.")
        if result.changes:
            runtime.ui.table(
                ["Tipo", "Ruta", "Antes", "Después"],
                (
                    (item.risk.value, item.path, str(item.before)[:60], str(item.after)[:60])
                    for item in result.changes
                ),
            )
        if result.draft_path:
            runtime.ui.ok(f"He preparado un borrador de actualización en {result.draft_path}.")
        elif runtime.context.dry_run:
            runtime.ui.ok("Solo he mostrado las diferencias; no he escrito ningún borrador.")
        else:
            runtime.ui.ok("No hay cambios que requieran un nuevo borrador.")
    return 0
