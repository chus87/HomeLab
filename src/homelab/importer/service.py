from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..prompts import PromptPort
from .analyzer import ComposeAnalyzer
from .generator import ModuleGenerator
from .models import ComposeAnalysis, ImportRequest, ImportResult
from .parser import parse_compose
from .source import ComposeSourceLoader
from .wizard import ImportWizard


class ImportComposeService:
    def __init__(
        self,
        *,
        apps_dir: Path,
        cache_dir: Path,
        source_loader: ComposeSourceLoader | None = None,
        analyzer: ComposeAnalyzer | None = None,
    ) -> None:
        self.apps_dir = apps_dir
        self.cache_dir = cache_dir
        self.source_loader = source_loader or ComposeSourceLoader()
        self.analyzer = analyzer or ComposeAnalyzer()

    def execute(
        self,
        request: ImportRequest,
        *,
        prompt: PromptPort,
        notify: Callable[[str], None] | None = None,
        review: Callable[[ComposeAnalysis], None] | None = None,
        dry_run: bool = False,
    ) -> ImportResult:
        source = self.source_loader.load(
            request.source,
            allow_http=request.allow_http,
            maximum_bytes=request.maximum_bytes,
        )
        compose = parse_compose(source.content)
        analysis = self.analyzer.analyze(source, compose)
        if review is not None:
            review(analysis)
        answers = ImportWizard(prompt, notify=notify).resolve(analysis, request)
        module_path, report_path = ModuleGenerator(self.apps_dir, self.cache_dir).generate(
            analysis,
            answers,
            dry_run=dry_run,
        )
        return ImportResult(analysis, module_path, "analysed" if dry_run else "generated", report_path)
