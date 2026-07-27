from __future__ import annotations

from collections.abc import Callable

from ..importer import ComposeAnalysis, ImportComposeService, ImportRequest, ImportResult
from ..prompts import PromptPort


class ImportComposeUseCase:
    """Analiza y genera módulos externos sin ejecutar el Compose recibido."""

    def __init__(self, service: ImportComposeService) -> None:
        self.service = service

    def execute(
        self,
        request: ImportRequest,
        *,
        prompt: PromptPort,
        notify: Callable[[str], None] | None = None,
        review: Callable[[ComposeAnalysis], None] | None = None,
        dry_run: bool = False,
    ) -> ImportResult:
        return self.service.execute(
            request,
            prompt=prompt,
            notify=notify,
            review=review,
            dry_run=dry_run,
        )
