from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from ..errors import ValidationError
from ..prompts import PromptOption, PromptPort
from .associated_files import AssociatedFileBundle, AssociatedFileKind, AssociatedFileResolver
from .env_files import EnvironmentBundle, EnvironmentFileResolver
from .models import AccessMode, ComposeAnalysis, ImportAnswers, ImportRequest, StoragePreference
from .rules import DecisionAction, RiskDecision

_ID_RE = re.compile(r"^[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?$")


def _friendly_name(app_id: str) -> str:
    return " ".join(part.capitalize() for part in app_id.split("-"))


def _default_homepage(analysis: ComposeAnalysis) -> str:
    if analysis.source.local_path:
        return "https://example.invalid/"
    parsed = urlsplit(analysis.source.final_source)
    return f"{parsed.scheme}://{parsed.netloc}/" if parsed.netloc else "https://example.invalid/"


def _best_proxy(analysis: ComposeAnalysis) -> tuple[str, int]:
    candidates = analysis.proxy_candidates
    common = [item for item in candidates if item.container_port in {80, 3000, 5000, 8000, 8080, 8090, 8096, 8123, 2283}]
    selected = common[0] if common else candidates[0] if candidates else None
    return (selected.service, selected.container_port) if selected else ("", 0)


class ImportWizard:
    def __init__(
        self,
        prompt: PromptPort,
        notify: Callable[[str], None] | None = None,
        *,
        environment_resolver: EnvironmentFileResolver | None = None,
        runtime_apps_dir: Path | None = None,
        associated_resolver: AssociatedFileResolver | None = None,
    ) -> None:
        self.prompt = prompt
        self.notify = notify or (lambda _message: None)
        self.environment_resolver = environment_resolver or EnvironmentFileResolver()
        self.runtime_apps_dir = runtime_apps_dir
        self.associated_resolver = associated_resolver or AssociatedFileResolver()

    def _resolve_identity(self, analysis: ComposeAnalysis, request: ImportRequest) -> tuple[str, str, str, str, str]:
        app_id = request.app_id or self.prompt.text(
            "¿Qué nombre corto quieres usar para esta aplicación?",
            analysis.project_name,
        ).strip()
        if not _ID_RE.fullmatch(app_id):
            raise ValidationError("El nombre corto solo puede contener minúsculas, números y guiones")
        name = request.name or self.prompt.text("¿Cómo quieres que aparezca su nombre?", _friendly_name(app_id)).strip()
        description = request.description or self.prompt.text(
            "Describe brevemente para qué sirve",
            f"Aplicación importada desde {analysis.source.final_source}",
        ).strip()
        category = request.category or "other"
        homepage = request.homepage or self.prompt.text(
            "Página oficial del proyecto (puedes dejar la propuesta)",
            _default_homepage(analysis),
        ).strip()
        return app_id, name, description, category, homepage

    def _resolve_access(self, analysis: ComposeAnalysis, request: ImportRequest) -> tuple[AccessMode, str, int]:
        access = request.access or AccessMode(self.prompt.select(
            "¿Desde dónde quieres poder abrirla?",
            (
                PromptOption("none", "No publicarla", "Solo hablará con los contenedores que necesite."),
                PromptOption("lan", "Solo desde casa", "NidoOps preparará el nombre local y Nginx Proxy Manager."),
                PromptOption("public", "Desde casa y desde Internet", "NidoOps preparará DuckDNS, SSL y Nginx Proxy Manager."),
            ),
            "lan",
        ))
        proxy_service = request.proxy_service
        proxy_port = request.proxy_port
        if access is AccessMode.NONE:
            return access, proxy_service, proxy_port
        default_service, default_port = _best_proxy(analysis)
        if not proxy_service:
            proxy_service, proxy_port = self._select_proxy(analysis, default_service, default_port)
        if not proxy_service or not 1 <= proxy_port <= 65535:
            raise ValidationError("Para publicar la aplicación necesito un servicio y un puerto interno válidos")
        return access, proxy_service, proxy_port

    def _select_proxy(self, analysis: ComposeAnalysis, default_service: str, default_port: int) -> tuple[str, int]:
        options = tuple(PromptOption(item.key(), f"{item.service}, puerto {item.container_port}") for item in analysis.proxy_candidates)
        if options:
            selected = self.prompt.select("¿Qué servicio muestra la pantalla principal?", options, options[0].value)
            service, raw_port = selected.split(":", 1)
            return service, int(raw_port.split("/", 1)[0])
        service = self.prompt.text("Nombre del servicio que ofrece la pantalla web", default_service).strip()
        port = int(self.prompt.text("Puerto interno de esa pantalla", str(default_port or 80)))
        return service, port

    def _resolve_storage(self, analysis: ComposeAnalysis, request: ImportRequest) -> dict[str, StoragePreference]:
        storage = dict(request.storage)
        for item in analysis.storage:
            selected = storage.get(item.resource_id)
            if selected is not None:
                self._validate_storage_choice(item.resource_id, selected, item.network_allowed)
                continue
            if item.resource_class == "database":
                storage[item.resource_id] = StoragePreference.LOCAL
                self.notify(f"Guardaré {item.resource_id} en el SSD local porque contiene una base de datos.")
                continue
            selected = StoragePreference(self.prompt.select(
                f"¿Dónde quieres guardar {item.resource_id}?",
                (
                    PromptOption("local", "En el SSD del servidor", "Más rápido; recomendado para configuración y datos pequeños."),
                    PromptOption("nas", "En el NAS", "Adecuado para fotos, vídeos, documentos y datos grandes."),
                ),
                item.recommended.value,
            ))
            self._validate_storage_choice(item.resource_id, selected, item.network_allowed)
            storage[item.resource_id] = selected
        return storage

    @staticmethod
    def _validate_storage_choice(resource_id: str, choice: StoragePreference, network_allowed: bool) -> None:
        if choice is StoragePreference.NAS and not network_allowed:
            raise ValidationError(f"{resource_id} no puede guardarse en una unidad de red")

    def _environment_root(self, analysis: ComposeAnalysis, request: ImportRequest, app_id: str) -> Path | None:
        if not analysis.environment_files:
            return request.files_dir
        suggested = request.files_dir
        if suggested is None and analysis.source.local_path is not None:
            local_root = analysis.source.local_path.parent
            if any((local_root / item.path).exists() for item in analysis.environment_files):
                suggested = local_root
        required = any(item.required for item in analysis.environment_files)
        if suggested is None and required and self.runtime_apps_dir is not None:
            suggested = self.runtime_apps_dir / app_id / "env"
        if suggested is None and not required:
            return None
        raw = str(suggested) if suggested else ""
        if request.files_dir is not None:
            return request.files_dir
        answer = self.prompt.text(
            "Esta aplicación necesita ficheros .env o de configuración. ¿En qué carpeta los has dejado?",
            raw,
        ).strip()
        if not answer:
            raise ValidationError("Necesito la carpeta que contiene los ficheros de entorno")
        return Path(answer).expanduser()

    def _resolve_environment(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
        app_id: str,
        decisions: tuple[RiskDecision, ...] = (),
    ) -> tuple[Path | None, EnvironmentBundle | None]:
        removed_services = {
            item.service for item in decisions
            if item.field == "env_file" and item.action is DecisionAction.REMOVE
        }
        references = tuple(
            item for item in analysis.environment_files
            if not item.services or not set(item.services).issubset(removed_services)
        )
        if not references:
            return request.files_dir, None
        effective_analysis = replace(analysis, environment_files=references)
        root = self._environment_root(effective_analysis, request, app_id)
        if root is None:
            return root, None
        self.notify(f"Leeré únicamente los nombres y valores necesarios desde {root}; no los copiaré al repositorio.")
        bundle = self.environment_resolver.resolve(references, root=root)
        insecure = [item.reference.path for item in bundle.files if item.insecure_permissions]
        if insecure:
            self.notify("Conviene limitar los permisos de estos ficheros a tu usuario: " + ", ".join(insecure))
        return root, bundle

    def _resolve_variables(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
        environment: EnvironmentBundle | None,
    ) -> dict[str, str]:
        variables = dict(environment.values if environment else {})
        variables.update(request.variables)
        for variable in analysis.variables:
            if variable.name in variables or variable.secret or variable.default:
                continue
            value = self.prompt.text(f"Necesito un valor para {variable.name}", variable.suggested).strip()
            if variable.required and not value:
                raise ValidationError(f"Falta un valor para {variable.name}")
            variables[variable.name] = value
        return variables

    def _resolve_image_tags(self, analysis: ComposeAnalysis, request: ImportRequest) -> dict[str, str]:
        image_tags = dict(request.image_tags)
        for service in analysis.services:
            if not self._image_is_mutable(service.image) or service.name in image_tags:
                continue
            tag = self.prompt.text(
                f"La imagen de {service.name} no fija una versión. ¿Qué etiqueta estable quieres usar?",
                "",
            ).strip()
            if not tag or tag.lower() == "latest":
                raise ValidationError(f"{service.name}: debes indicar una etiqueta concreta distinta de latest")
            image_tags[service.name] = tag
        return image_tags

    @staticmethod
    def _image_is_mutable(image: str) -> bool:
        if not image:
            return False
        without_digest = image.split("@", 1)[0]
        slash = without_digest.rfind("/")
        colon = without_digest.rfind(":")
        return colon <= slash or without_digest[colon + 1 :].lower() == "latest"

    def _resolve_risks(self, analysis: ComposeAnalysis, request: ImportRequest) -> tuple[frozenset[str], tuple[RiskDecision, ...]]:
        accepted = set(request.accepted_risks)
        decisions: list[RiskDecision] = []
        for finding in analysis.confirmations:
            key = finding.key()
            action = request.risk_actions.get(key) or request.risk_actions.get(finding.code)
            if action is None and finding.code in accepted:
                action = DecisionAction.PRESERVE
            if action is None and finding.allowed_actions:
                options = tuple(
                    PromptOption(
                        item.value,
                        {
                            DecisionAction.PRESERVE: "Conservarlo",
                            DecisionAction.REMOVE: "Eliminarlo",
                            DecisionAction.REMAP: "Moverlo a una ruta gestionada",
                            DecisionAction.PROVIDE_FILES: "Aportar los archivos necesarios",
                            DecisionAction.MANUAL: "Dejarlo para revisión manual",
                            DecisionAction.CANCEL: "Cancelar la importación",
                        }[item],
                    )
                    for item in finding.allowed_actions
                )
                default = (finding.recommended_action or finding.allowed_actions[0]).value
                action = DecisionAction(self.prompt.select(
                    f"{finding.title}. {finding.explanation} ¿Qué quieres hacer?",
                    options,
                    default,
                ))
            if action is None:
                if not self.prompt.confirm(f"{finding.title}. {finding.explanation} ¿Quieres conservarlo?", False):
                    raise ValidationError(f"Importación cancelada por el riesgo {finding.code}")
                action = DecisionAction.PRESERVE
            if action is DecisionAction.CANCEL:
                raise ValidationError(f"Importación cancelada por decisión sobre {finding.code}")
            if action is DecisionAction.PRESERVE:
                accepted.add(finding.code)
            decisions.append(RiskDecision(
                code=finding.code,
                service=finding.service,
                field=finding.field,
                action=action,
                fingerprint=finding.fingerprint,
                reason=request.risk_reasons.get(key, request.risk_reasons.get(finding.code, "")),
            ))
        return frozenset(accepted), tuple(decisions)


    @staticmethod
    def _associated_field(kind: AssociatedFileKind) -> str:
        return {
            AssociatedFileKind.CONFIG: "configs",
            AssociatedFileKind.SECRET: "secrets",
            AssociatedFileKind.BUILD: "build",
            AssociatedFileKind.INCLUDE: "include",
            AssociatedFileKind.LABEL: "label_file",
        }[kind]

    def _resolve_associated(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
        decisions: tuple[RiskDecision, ...],
        current_root: Path | None,
    ) -> AssociatedFileBundle | None:
        if not analysis.associated_files:
            return None
        by_field = {(item.service, item.field): item.action for item in decisions}
        selected = tuple(
            item
            for item in analysis.associated_files
            if by_field.get((item.service, self._associated_field(item.kind)), DecisionAction.PROVIDE_FILES)
            in {DecisionAction.PROVIDE_FILES, DecisionAction.PRESERVE, DecisionAction.MANUAL}
        )
        if not selected:
            return None
        root = request.files_dir or current_root
        if root is None and analysis.source.local_path is not None:
            root = analysis.source.local_path.parent
        if root is None:
            raw = self.prompt.text(
                "También necesito los archivos asociados (configuración, secretos o build). ¿En qué carpeta los has dejado?",
                "",
            ).strip()
            if not raw:
                raise ValidationError("Necesito la carpeta con los archivos asociados")
            root = Path(raw).expanduser()
        bundle = self.associated_resolver.resolve(selected, root=root)
        self.notify(f"He verificado {len(bundle.files)} archivos o directorios asociados sin ejecutar su contenido.")
        return bundle

    def _resolve_activation(self, request: ImportRequest, decisions: tuple[RiskDecision, ...]) -> bool:
        if any(item.action is DecisionAction.MANUAL for item in decisions):
            self.notify("La aplicación quedará como borrador porque hay decisiones pendientes de revisión manual.")
            return False
        if request.activate:
            return True
        return self.prompt.confirm("¿Quieres dejar el módulo visible en la lista de aplicaciones?", False)

    def resolve(self, analysis: ComposeAnalysis, request: ImportRequest) -> ImportAnswers:
        if analysis.blockers:
            details = ", ".join(item.code for item in analysis.blockers)
            raise ValidationError(f"El Compose está incompleto o dañado y no puedo continuar: {details}")
        app_id, name, description, category, homepage = self._resolve_identity(analysis, request)
        access, proxy_service, proxy_port = self._resolve_access(analysis, request)
        accepted, decisions = self._resolve_risks(analysis, request)
        environment_root, environment = self._resolve_environment(analysis, request, app_id, decisions)
        associated = self._resolve_associated(analysis, request, decisions, environment_root)
        return ImportAnswers(
            app_id=app_id,
            name=name,
            description=description,
            category=category,
            homepage=homepage,
            access=access,
            proxy_service=proxy_service,
            proxy_port=proxy_port,
            storage=self._resolve_storage(analysis, request),
            variables=self._resolve_variables(analysis, request, environment),
            image_tags=self._resolve_image_tags(analysis, request),
            accepted_risks=accepted,
            keep_ports=request.keep_ports,
            activate=self._resolve_activation(request, decisions),
            risk_decisions=decisions,
            environment_root=environment_root,
            environment=environment,
            associated=associated,
        )
