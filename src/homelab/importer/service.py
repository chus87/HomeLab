from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import yaml

from ..errors import ValidationError
from ..prompts import PromptPort
from .analyzer import ComposeAnalyzer
from .cache import ImportCache
from .diffing import ImportChange, diff_mappings
from .generator import ModuleGenerator
from .merge import merge_compose_documents
from .models import ComposeAnalysis, ImportRequest, ImportResult, RefreshComposeResult, SourceDocument
from .rules import DecisionAction
from .parser import parse_compose
from .sessions import ImportSession, ImportSessionStore, ImportState
from .source import ComposeSourceLoader
from .typed_compose import ComposeProjectSpec
from .wizard import ImportWizard


class ImportComposeService:
    def __init__(
        self,
        *,
        apps_dir: Path,
        cache_dir: Path,
        runtime_apps_dir: Path | None = None,
        source_loader: ComposeSourceLoader | None = None,
        analyzer: ComposeAnalyzer | None = None,
    ) -> None:
        self.apps_dir = apps_dir
        self.cache_dir = cache_dir
        self.runtime_apps_dir = runtime_apps_dir
        self.source_loader = source_loader or ComposeSourceLoader()
        self.analyzer = analyzer or ComposeAnalyzer()
        self.cache = ImportCache(cache_dir / "content")
        self.sessions = ImportSessionStore(cache_dir / "sessions")

    def _load_source(self, source: str, request: ImportRequest) -> SourceDocument:
        remote = source.startswith(("https://", "http://"))
        cached = self.cache.get(source) if remote and request.use_cache and not request.refresh else None
        if cached is not None:
            return cached
        document = self.source_loader.load(
            source,
            allow_http=request.allow_http,
            maximum_bytes=request.maximum_bytes,
        )
        if request.use_cache:
            self.cache.put(document)
        return document

    @staticmethod
    def _combined_source(documents: tuple[SourceDocument, ...], merged: dict[str, object]) -> SourceDocument:
        content = yaml.safe_dump(merged, sort_keys=False, allow_unicode=True).encode("utf-8")
        digest = hashlib.sha256(b"".join(bytes.fromhex(item.sha256) for item in documents)).hexdigest()
        return SourceDocument(
            source=" + ".join(item.source for item in documents),
            final_source=" + ".join(item.final_source for item in documents),
            content=content,
            sha256=digest,
            local_path=documents[0].local_path if len(documents) == 1 else None,
        )

    def _save_session(
        self,
        session_id: str,
        state: ImportState,
        source: SourceDocument,
        *,
        app_id: str = "",
        pending_files: tuple[str, ...] = (),
        pending_decisions: tuple[str, ...] = (),
    ) -> None:
        self.sessions.save(ImportSession(
            session_id=session_id,
            state=state,
            source=source.source,
            source_sha256=source.sha256,
            app_id=app_id,
            pending_files=pending_files,
            pending_decisions=pending_decisions,
            updated_at=datetime.now(UTC).isoformat(),
        ))

    def _analyse(self, request: ImportRequest) -> tuple[str, SourceDocument, ComposeAnalysis]:
        sources = (request.source, *request.overrides)
        documents = tuple(self._load_source(item, request) for item in sources)
        parsed = tuple(parse_compose(item.content) for item in documents)
        merged = merge_compose_documents(parsed)
        source = self._combined_source(documents, merged)
        session_id = request.session_id or source.sha256[:12]
        if request.resume:
            previous = self.sessions.load(session_id)
            if previous.source_sha256 != source.sha256:
                raise ValidationError("El Compose ha cambiado desde que se guardó la sesión; hay que revisarlo de nuevo")
        self._save_session(session_id, ImportState.ACQUIRED, source)
        project = ComposeProjectSpec.from_mapping(
            merged,
            sources=tuple(item.final_source for item in documents),
            active_profiles=request.profiles,
        )
        self._save_session(session_id, ImportState.PARSED, source)
        analysis = self.analyzer.analyze(source, project)
        self._save_session(
            session_id,
            ImportState.ANALYSED,
            source,
            pending_files=tuple(item.path for item in analysis.environment_files if item.required),
            pending_decisions=tuple(item.key() for item in analysis.confirmations),
        )
        return session_id, source, analysis

    @staticmethod
    def _required_files(analysis: ComposeAnalysis) -> tuple[str, ...]:
        files = [item.path for item in analysis.environment_files if item.required]
        files.extend(item.path for item in analysis.associated_files if item.required)
        return tuple(dict.fromkeys(files))

    @staticmethod
    def _unresolved_decisions(analysis: ComposeAnalysis, request: ImportRequest) -> tuple[str, ...]:
        unresolved: list[str] = []
        for finding in analysis.confirmations:
            if (
                finding.key() not in request.risk_actions
                and finding.code not in request.risk_actions
                and finding.code not in request.accepted_risks
            ):
                unresolved.append(finding.key())
        return tuple(unresolved)

    def _waiting_state(
        self,
        analysis: ComposeAnalysis,
        request: ImportRequest,
    ) -> tuple[ImportState | None, tuple[str, ...], tuple[str, ...]]:
        files = self._required_files(analysis)
        decisions = self._unresolved_decisions(analysis, request)
        source_root_available = analysis.source.local_path is not None
        if files and request.files_dir is None and self.runtime_apps_dir is None and not source_root_available:
            return ImportState.WAITING_FOR_FILES, files, decisions
        if decisions:
            return ImportState.WAITING_FOR_DECISIONS, files, decisions
        return None, files, decisions

    @staticmethod
    def _reused_risk_inputs(
        previous: dict[str, object],
        analysis: ComposeAnalysis,
    ) -> tuple[dict[str, DecisionAction], dict[str, str]]:
        raw_decisions = previous.get("decisions", [])
        if not isinstance(raw_decisions, list):
            return {}, {}
        findings = {item.key(): item for item in analysis.confirmations}
        actions: dict[str, DecisionAction] = {}
        reasons: dict[str, str] = {}
        for raw in raw_decisions:
            if not isinstance(raw, dict):
                continue
            try:
                key = f"{raw['code']}:{raw.get('service', '')}:{raw.get('field', '')}"
                finding = findings[key]
                if str(raw.get("fingerprint", "")) != finding.fingerprint:
                    continue
                action = DecisionAction(str(raw["action"]))
            except (KeyError, ValueError):
                continue
            if action is DecisionAction.CANCEL:
                continue
            actions[key] = action
            reason = str(raw.get("reason", ""))
            if reason:
                reasons[key] = reason
        return actions, reasons

    def execute(
        self,
        request: ImportRequest,
        *,
        prompt: PromptPort,
        notify: Callable[[str], None] | None = None,
        review: Callable[[ComposeAnalysis], None] | None = None,
        dry_run: bool = False,
    ) -> ImportResult:
        session_id = request.session_id
        source: SourceDocument | None = None
        try:
            session_id, source, analysis = self._analyse(request)
            if review is not None:
                review(analysis)
            waiting_state, pending_files, pending_decisions = self._waiting_state(analysis, request)
            if waiting_state is not None:
                self._save_session(
                    session_id,
                    waiting_state,
                    source,
                    pending_files=pending_files,
                    pending_decisions=pending_decisions,
                )
            answers = ImportWizard(
                prompt,
                notify=notify,
                runtime_apps_dir=self.runtime_apps_dir,
            ).resolve(analysis, request)
            self._save_session(session_id, ImportState.READY, source, app_id=answers.app_id)
            module_path, report_path = ModuleGenerator(self.apps_dir, self.cache_dir).generate(
                analysis,
                answers,
                dry_run=dry_run,
            )
            final_state = ImportState.ANALYSED if dry_run else ImportState.GENERATED
            self._save_session(session_id, final_state, source, app_id=answers.app_id)
            return ImportResult(
                analysis,
                module_path,
                "analysed" if dry_run else "generated",
                report_path,
                session_id,
                final_state.value,
            )
        except Exception as exc:
            if source is not None and session_id:
                try:
                    current = self.sessions.load(session_id)
                except ValidationError:
                    current = None
                if isinstance(exc, ValidationError) and "cancelada" in str(exc).lower():
                    state = ImportState.CANCELLED
                elif current is not None and current.state in {ImportState.WAITING_FOR_FILES, ImportState.WAITING_FOR_DECISIONS}:
                    state = current.state
                else:
                    state = ImportState.FAILED
                self._save_session(
                    session_id,
                    state,
                    source,
                    pending_files=current.pending_files if current else (),
                    pending_decisions=current.pending_decisions if current else (),
                )
            raise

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
        snapshot_path = self.apps_dir / app_id / "IMPORT_SNAPSHOT.json"
        if not snapshot_path.is_file():
            raise ValidationError(f"{app_id} no contiene un snapshot de importación")
        previous = json.loads(snapshot_path.read_text(encoding="utf-8"))
        if not isinstance(previous, dict) or not isinstance(previous.get("compose"), dict):
            raise ValidationError(f"El snapshot de {app_id} está dañado")
        effective = replace(request, app_id=app_id, activate=False, refresh=True)
        session_id, source, analysis = self._analyse(effective)
        reused_actions, reused_reasons = self._reused_risk_inputs(previous, analysis)
        effective = replace(
            effective,
            risk_actions={**reused_actions, **effective.risk_actions},
            risk_reasons={**reused_reasons, **effective.risk_reasons},
        )
        if review is not None:
            review(analysis)
        changes = diff_mappings(previous["compose"], analysis.compose.to_mapping())
        if not changes or dry_run:
            return RefreshComposeResult(analysis, changes, None, session_id)
        answers = ImportWizard(
            prompt,
            notify=notify,
            runtime_apps_dir=self.runtime_apps_dir,
        ).resolve(analysis, effective)
        draft_root = self.cache_dir / "drafts" / f"{app_id}-{source.sha256[:8]}"
        if draft_root.exists():
            import shutil
            shutil.rmtree(draft_root)
        draft_path, _report = ModuleGenerator(draft_root, self.cache_dir).generate(analysis, answers)
        return RefreshComposeResult(analysis, changes, draft_path, session_id)
