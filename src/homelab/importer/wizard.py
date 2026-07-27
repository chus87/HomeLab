from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

from ..errors import ValidationError
from ..prompts import PromptOption, PromptPort
from .models import (
    AccessMode,
    ComposeAnalysis,
    ImportAnswers,
    ImportRequest,
    RiskLevel,
    StoragePreference,
)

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
    def __init__(self, prompt: PromptPort, notify: Callable[[str], None] | None = None) -> None:
        self.prompt = prompt
        self.notify = notify or (lambda _message: None)

    def _resolve_identity(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> tuple[str, str, str, str, str]:
        app_id = request.app_id or self.prompt.text(
            "¿Qué nombre corto quieres usar para esta aplicación?",
            analysis.project_name,
        ).strip()
        if not _ID_RE.fullmatch(app_id):
            raise ValidationError("El nombre corto solo puede contener minúsculas, números y guiones")
        name = request.name or self.prompt.text(
            "¿Cómo quieres que aparezca su nombre?",
            _friendly_name(app_id),
        ).strip()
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

    def _resolve_access(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> tuple[AccessMode, str, int]:
        access = request.access or AccessMode(self.prompt.select(
            "¿Desde dónde quieres poder abrirla?",
            (
                PromptOption("none", "No publicarla", "Solo quedará disponible para sus propios contenedores."),
                PromptOption("lan", "Desde casa", "Se añadirá al DNS local y a Nginx Proxy Manager."),
                PromptOption("public", "Desde casa y desde Internet", "Usará DuckDNS, certificado y Nginx Proxy Manager."),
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

    def _select_proxy(
        self,
        analysis: ComposeAnalysis,
        default_service: str,
        default_port: int,
    ) -> tuple[str, int]:
        options = tuple(
            PromptOption(item.key(), f"{item.service}, puerto {item.container_port}")
            for item in analysis.proxy_candidates
        )
        if options:
            selected = self.prompt.select(
                "¿Qué servicio muestra la interfaz principal?",
                options,
                options[0].value,
            )
            service, raw_port = selected.split(":", 1)
            return service, int(raw_port.split("/", 1)[0])
        service = self.prompt.text("Nombre del servicio que ofrece la web", default_service).strip()
        port = int(self.prompt.text("Puerto interno de esa web", str(default_port or 80)))
        return service, port

    def _resolve_storage(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> dict[str, StoragePreference]:
        storage = dict(request.storage)
        for item in analysis.storage:
            selected = storage.get(item.resource_id)
            if selected is not None:
                self._validate_storage_choice(item.resource_id, selected, item.network_allowed)
                continue
            if item.resource_class == "database":
                storage[item.resource_id] = StoragePreference.LOCAL
                self.notify(
                    f"Guardaré {item.resource_id} en el SSD local porque contiene una base de datos. "
                    "Así evitamos problemas de rendimiento y corrupción."
                )
                continue
            selected = StoragePreference(self.prompt.select(
                f"¿Dónde quieres guardar {item.resource_id}?",
                (
                    PromptOption("local", "En el SSD del servidor", "Más rápido; recomendado para configuración y datos pequeños."),
                    PromptOption("nas", "En el NAS", "Adecuado para fotos, vídeos, documentos y otros datos grandes."),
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

    def _resolve_variables(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> dict[str, str]:
        variables = dict(request.variables)
        for variable in analysis.variables:
            if variable.name in variables or variable.secret or variable.default:
                continue
            value = self.prompt.text(
                f"Necesito un valor para {variable.name}",
                variable.suggested,
            ).strip()
            if variable.required and not value:
                raise ValidationError(f"Falta un valor para {variable.name}")
            variables[variable.name] = value
        return variables

    def _resolve_image_tags(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> dict[str, str]:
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
        without_digest = image.split("@", 1)[0]
        slash = without_digest.rfind("/")
        colon = without_digest.rfind(":")
        return colon <= slash or without_digest[colon + 1 :].lower() == "latest"

    def _resolve_risks(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> frozenset[str]:
        accepted = set(request.accepted_risks)
        for finding in analysis.confirmations:
            if finding.code in accepted:
                continue
            if not self.prompt.confirm(
                f"{finding.title}. {finding.explanation} ¿Quieres conservarlo?",
                False,
            ):
                raise ValidationError(f"Importación cancelada por el riesgo {finding.code}")
            accepted.add(finding.code)
        return frozenset(accepted)

    def _resolve_activation(self, request: ImportRequest) -> bool:
        if request.activate:
            return True
        return self.prompt.confirm(
            "¿Quieres dejar el módulo disponible en la lista de aplicaciones?",
            False,
        )

    def resolve(self, analysis: ComposeAnalysis, request: ImportRequest) -> ImportAnswers:
        if analysis.blockers:
            details = ", ".join(item.code for item in analysis.blockers)
            raise ValidationError(
                "No puedo convertir este Compose de forma segura todavía. "
                f"Hay decisiones que requieren un estudio manual: {details}"
            )
        app_id, name, description, category, homepage = self._resolve_identity(analysis, request)
        access, proxy_service, proxy_port = self._resolve_access(analysis, request)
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
            variables=self._resolve_variables(analysis, request),
            image_tags=self._resolve_image_tags(analysis, request),
            accepted_risks=self._resolve_risks(analysis, request),
            keep_ports=request.keep_ports,
            activate=self._resolve_activation(request),
        )
