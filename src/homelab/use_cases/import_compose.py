from __future__ import annotations

from collections.abc import Callable

from ..importer import ComposeAnalysis, ImportComposeService, ImportRequest, ImportResult, RefreshComposeResult
from ..prompts import PromptPort


class ImportComposeUseCase:
    """Analiza, genera y actualiza módulos externos sin ejecutar el Compose recibido."""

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
        return self.service.execute(request, prompt=prompt, notify=notify, review=review, dry_run=dry_run)

    def refresh(
        self,
        app_id: str,
        request: ImportRequest,
        *,
        prompt: PromptPort,
        notify: Callable[[str], None] | None = None,
        review: Callable[[ComposeAnalysis], None] | None = None,
        dry_run: bool = False,
    ) -> RefreshComposeResult:
        return self.service.refresh(
            app_id,
            request,
            prompt=prompt,
            notify=notify,
            review=review,
            dry_run=dry_run,
        )
