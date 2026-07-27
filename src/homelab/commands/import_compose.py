from __future__ import annotations

import argparse

from ..errors import ValidationError
from ..importer import AccessMode, ComposeAnalysis, ImportRequest, RiskLevel, StoragePreference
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
    if analysis.findings:
        labels = {RiskLevel.INFO: "Información", RiskLevel.WARNING: "Conviene revisar", RiskLevel.BLOCKER: "Necesita estudio manual"}
        runtime.ui.table(
            ["Nivel", "Código", "Qué he encontrado"],
            ((labels[item.level], item.code, item.title) for item in analysis.findings),
        )
    if analysis.blockers:
        runtime.ui.warning(
            "No voy a generar ni ejecutar nada mientras haya puntos que necesiten una revisión manual. "
            "El servidor queda sin cambios."
        )
    else:
        runtime.ui.ok("No he encontrado ningún bloqueo. Ahora te preguntaré solo las decisiones necesarias.")


def cmd_import_compose(runtime: Runtime, args: argparse.Namespace) -> int:
    runtime.ui.header("Incorporar una aplicación externa")
    runtime.ui.info(
        "Primero descargaré y estudiaré el Compose sin ejecutarlo. "
        "Después te enseñaré los riesgos y te preguntaré dónde guardar los datos y cómo quieres acceder."
    )
    raw_storage = _pairs(args.import_storage, label="--storage")
    storage: dict[str, StoragePreference] = {}
    for resource_id, value in raw_storage.items():
        try:
            storage[resource_id] = StoragePreference(value)
        except ValueError as exc:
            raise ValidationError(f"{resource_id}: el destino debe ser local o nas") from exc
    request = ImportRequest(
        source=args.source,
        app_id=args.import_app_id or "",
        name=args.import_name or "",
        description=args.import_description or "",
        category=args.import_category,
        homepage=args.import_homepage or "",
        access=AccessMode(args.import_access) if args.import_access else None,
        proxy_service=args.import_proxy_service or "",
        proxy_port=args.import_proxy_port or 0,
        storage=storage,
        variables=_pairs(args.import_value, label="--value"),
        image_tags=_pairs(args.import_image_tag, label="--image-tag"),
        accepted_risks=frozenset(args.import_accept_risk),
        keep_ports=frozenset(args.import_keep_port),
        activate=args.import_activate,
        allow_http=args.import_allow_http,
        maximum_bytes=args.import_max_bytes,
    )
    prompt = default_prompt(
        non_interactive=runtime.context.non_interactive,
        assume_yes=runtime.context.assume_yes,
    )
    result = runtime.application.import_compose.execute(
        request,
        prompt=prompt,
        notify=runtime.ui.info,
        review=lambda analysis: _review(runtime, analysis),
        dry_run=runtime.context.dry_run,
    )
    runtime.ui.json(result.to_mapping()) if (runtime.context.output_json or runtime.context.output_json_lines) else None
    if not runtime.context.output_json and not runtime.context.output_json_lines:
        if runtime.context.dry_run:
            runtime.ui.ok("El estudio ha terminado. Como elegiste --dry-run, no he escrito ningún archivo.")
        else:
            runtime.ui.ok(f"He creado el módulo en {result.module_path}.")
            runtime.ui.info(
                "Todavía no se ha instalado ningún contenedor. Lee IMPORT_REPORT.md y valida el módulo antes de activarlo."
            )
    return 0
