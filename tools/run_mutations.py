#!/usr/bin/env python3
"""Campaña de mutaciones reproducible para el núcleo crítico.

No depende de mutmut ni modifica permanentemente el árbol: cada mutación se
aplica de forma temporal, se ejecuta la suite Python y el archivo original se
restaura incluso si pytest falla o el proceso se interrumpe.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_ACTIVE_RESTORE: tuple[Path, str] | None = None


def _restore_and_exit(signum: int, _frame: object) -> None:
    global _ACTIVE_RESTORE
    if _ACTIVE_RESTORE is not None:
        path, original = _ACTIVE_RESTORE
        path.write_text(original, encoding="utf-8")
        _ACTIVE_RESTORE = None
    raise SystemExit(128 + signum)


signal.signal(signal.SIGTERM, _restore_and_exit)
signal.signal(signal.SIGINT, _restore_and_exit)


@dataclass(frozen=True, slots=True)
class Mutation:
    mutation_id: str
    path: str
    original: str
    replacement: str


MUTATIONS: tuple[Mutation, ...] = (
    Mutation("config-unknown-keys", "src/homelab/config_validation.py", "    if unknown:\n", "    if not unknown:\n"),
    Mutation("config-schema-version", "src/homelab/config_validation.py", '    if data.get("schema_version") != CONFIG_SCHEMA_VERSION:\n', '    if data.get("schema_version") == CONFIG_SCHEMA_VERSION:\n'),
    Mutation("config-local-root", "src/homelab/config_validation.py", '    if not local_root.startswith("/"):\n', '    if local_root.startswith("/"):\n'),
    Mutation("config-migration-presence", "src/homelab/config_validation.py", "    if migration is not None:\n", "    if migration is None:\n"),
    Mutation("config-admin-keys", "src/homelab/config_validation.py", '    if set(admin) - {"user", "email"}:\n', '    if not set(admin) - {"user", "email"}:\n'),
    Mutation("config-admin-user", "src/homelab/config_validation.py", '    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", user):\n', '    if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", user):\n'),
    Mutation("config-storage-mode", "src/homelab/config_validation.py", '    if storage["mode"] not in {"auto", "local", "hybrid"}:\n', '    if storage["mode"] in {"auto", "local", "hybrid"}:\n'),
    Mutation("config-storage-backend", "src/homelab/config_validation.py", '    if storage["active_backend"] not in {"unknown", "local", "nas"}:\n', '    if storage["active_backend"] in {"unknown", "local", "nas"}:\n'),
    Mutation("config-backup-backend", "src/homelab/config_validation.py", '    if backup["backend"] not in {"filesystem", "restic"}:\n', '    if backup["backend"] in {"filesystem", "restic"}:\n'),
    Mutation("config-proxy-name", "src/homelab/config_validation.py", '    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", str(network["proxy_name"])):\n', '    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", str(network["proxy_name"])):\n'),
    Mutation("config-backup-days", "src/homelab/config_validation.py", "    if not isinstance(days, list) or not days or not all(isinstance(day, str) for day in days) or not set(days) <= VALID_DAYS:\n", "    if isinstance(days, list) or not days or not all(isinstance(day, str) for day in days) or not set(days) <= VALID_DAYS:\n"),
    Mutation("config-update-day", "src/homelab/config_validation.py", '    if schedules["system_update_day"] not in VALID_DAYS:\n', '    if schedules["system_update_day"] in VALID_DAYS:\n'),
    Mutation("config-time-combination", "src/homelab/config_validation.py", "    if not TIME_RE.fullmatch(backup_time) or not TIME_RE.fullmatch(update_time):\n", "    if not TIME_RE.fullmatch(backup_time) and not TIME_RE.fullmatch(update_time):\n"),
    Mutation("config-retention-boundary", "src/homelab/config_validation.py", "or not 1 <= retention <= 100", "or not 2 <= retention <= 100"),
    Mutation("config-app-id", "src/homelab/config_validation.py", "    if not APP_ID_RE.fullmatch(app_id):\n", "    if APP_ID_RE.fullmatch(app_id):\n"),
    Mutation("config-app-unknown", "src/homelab/config_validation.py", "    if set(app) - allowed:\n", "    if not set(app) - allowed:\n"),
    Mutation("config-app-selected", "src/homelab/config_validation.py", '    if "selected" not in app or not isinstance(app["selected"], bool):\n', '    if "selected" not in app and not isinstance(app["selected"], bool):\n'),
    Mutation("config-app-access", "src/homelab/config_validation.py", '    if app.get("access", "none") not in {"public", "lan", "none"}:\n', '    if app.get("access", "none") in {"public", "lan", "none"}:\n'),
    Mutation("config-feature-duplicates", "src/homelab/config_validation.py", "    if len(features) != len(set(features)):\n", "    if len(features) == len(set(features)):\n"),
    Mutation("config-feature-id", "src/homelab/config_validation.py", "        if not APP_ID_RE.fullmatch(feature):\n", "        if APP_ID_RE.fullmatch(feature):\n"),
    Mutation("config-storage-paths", "src/homelab/config_validation.py", "    if not _is_object(paths):\n", "    if _is_object(paths):\n"),
    Mutation("migration-default-selection", "src/homelab/config_migrations.py", "    return deepcopy(defaults if value is None else value)\n", "    return deepcopy(defaults if value is not None else value)\n"),
    Mutation("migration-target-check", "src/homelab/config_migrations.py", "    if version >= target:\n", "    if version > target:\n"),
    Mutation("migration-target-version", "src/homelab/config_migrations.py", '    migrated["schema_version"] = target\n', '    migrated["schema_version"] = target + 1\n'),
    Mutation("migration-app-normalization", "src/homelab/config_migrations.py", "    if not isinstance(raw_apps, dict):\n", "    if isinstance(raw_apps, dict):\n"),
    Mutation("uow-root-transaction", "src/homelab/db/unit_of_work.py", "        owns_root_transaction = not self._stack and not self.connection.in_transaction\n", "        owns_root_transaction = bool(self._stack) and not self.connection.in_transaction\n"),
    Mutation("uow-commit-token", "src/homelab/db/unit_of_work.py", "        if token is None:\n            self.connection.commit()\n", "        if token is not None:\n            self.connection.commit()\n"),
    Mutation("uow-stack-order", "src/homelab/db/unit_of_work.py", "        if not self._stack or self._stack[-1] != token:\n", "        if not self._stack and self._stack[-1] != token:\n"),
    Mutation("planner-version-direction", "src/homelab/planning/planner.py", '            return "upgrade" if compare_versions(target, current.version) > 0 else "downgrade"\n', '            return "upgrade" if compare_versions(target, current.version) < 0 else "downgrade"\n'),
    Mutation("planner-checksum", "src/homelab/planning/planner.py", "        if current.module_checksum != desired_checksum:\n", "        if current.module_checksum == desired_checksum:\n"),
    Mutation("import-source-https", "src/homelab/importer/source.py", "        if parsed.scheme not in allowed_schemes:\n", "        if parsed.scheme in allowed_schemes:\n"),
    Mutation("import-source-public-address", "src/homelab/importer/source.py", "        if not addresses or not all(_is_public(address) for address in addresses):\n", "        if not addresses and not all(_is_public(address) for address in addresses):\n"),
    Mutation("import-source-size", "src/homelab/importer/source.py", "                    if total > maximum_bytes:\n", "                    if total < maximum_bytes:\n"),
    Mutation("import-parser-alias-limit", "src/homelab/importer/parser.py", "    if len(_ANCHOR_RE.findall(content)) + len(_ALIAS_RE.findall(content)) > 100:\n", "    if len(_ANCHOR_RE.findall(content)) + len(_ALIAS_RE.findall(content)) > 1000:\n"),
    Mutation("import-rule-presence", "src/homelab/importer/rules.py", "        if context.value in (None, False, \"\", [], {}):\n", "        if context.value not in (None, False, \"\", [], {}):\n"),
    Mutation("import-analyzer-host-mount", "src/homelab/importer/analyzer.py", "        if \"docker.sock\" in mount_source:\n", "        if \"docker.sock\" not in mount_source:\n"),
    Mutation("import-wizard-database-local", "src/homelab/importer/wizard.py", "            if item.resource_class == \"database\":\n", "            if item.resource_class != \"database\":\n"),
    Mutation("import-generator-image-latest", "src/homelab/importer/generator.py", "    if resolved[colon + 1 :].lower() == \"latest\":\n", "    if resolved[colon + 1 :].lower() != \"latest\":\n"),
    Mutation("import-generator-no-new-privileges", "src/homelab/importer/generator.py", '    service["security_opt"] = [*existing_security, "no-new-privileges:true"]\n', '    service["security_opt"] = [*existing_security, "no-new-privileges:false"]\n'),
    Mutation("import-generator-existing-destination", "src/homelab/importer/generator.py", "        if destination.exists():\n", "        if not destination.exists():\n"),
    Mutation("import-env-required", "src/homelab/importer/env_files.py", "                if reference.required:\n", "                if not reference.required:\n"),
    Mutation("import-env-size", "src/homelab/importer/env_files.py", "            if len(content) > self.maximum_bytes:\n", "            if len(content) < self.maximum_bytes:\n"),
    Mutation("import-env-secret-permissions", "src/homelab/importer/env_files.py", "                insecure_permissions=bool(mode & 0o077 and secret_names),\n", "                insecure_permissions=bool(mode & 0o077 and not secret_names),\n"),
    Mutation("import-session-id", "src/homelab/importer/sessions.py", "        if not session_id or any(char not in \"abcdefghijklmnopqrstuvwxyz0123456789-\" for char in session_id):\n", "        if not session_id and any(char not in \"abcdefghijklmnopqrstuvwxyz0123456789-\" for char in session_id):\n"),
    Mutation("import-cache-integrity", "src/homelab/importer/cache.py", "        if hashlib.sha256(content).hexdigest() != digest:\n", "        if hashlib.sha256(content).hexdigest() == digest:\n"),
    Mutation("import-profile-selection", "src/homelab/importer/typed_compose.py", "            if not service.profiles or bool(active_profiles.intersection(service.profiles))\n", "            if service.profiles and bool(active_profiles.intersection(service.profiles))\n"),
    Mutation("import-risk-fingerprint", "src/homelab/importer/service.py", "                if str(raw.get(\"fingerprint\", \"\")) != finding.fingerprint:\n", "                if str(raw.get(\"fingerprint\", \"\")) == finding.fingerprint:\n"),
    Mutation("import-waiting-files", "src/homelab/importer/service.py", "            return ImportState.WAITING_FOR_FILES, files, decisions\n", "            return ImportState.WAITING_FOR_DECISIONS, files, decisions\n"),
    Mutation("import-associated-integrity", "src/homelab/importer/associated_files.py", "        if digest != snapshot.sha256 or size != snapshot.size_bytes:\n", "        if digest == snapshot.sha256 and size == snapshot.size_bytes:\n"),
    Mutation("import-associated-collision", "src/homelab/importer/associated_files.py", "            if previous is not None and previous.source_path != snapshot.source_path:\n", "            if previous is None and previous.source_path != snapshot.source_path:\n"),
    Mutation("import-backup-postgres", "src/homelab/importer/backup_strategies.py", "            if \"postgres\" in value:\n", "            if \"postgres\" not in value:\n"),
    Mutation("import-performance-budget", "src/homelab/importer/performance.py", "        if services <= self.small_services:\n", "        if services < self.small_services:\n"),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ejecuta mutaciones del núcleo crítico de NidoOps")
    parser.add_argument("--report", type=Path, required=True, help="Ruta del informe JSON")
    parser.add_argument("--timeout", type=int, default=90, help="Timeout por mutante en segundos")
    parser.add_argument("--start-index", type=int, default=0, help="Índice inicial, basado en cero")
    parser.add_argument("--max-mutants", type=int, default=len(MUTATIONS), help="Máximo de mutantes")
    return parser.parse_args()


def run_mutation(mutation: Mutation, timeout: int) -> dict[str, object]:
    global _ACTIVE_RESTORE
    path = ROOT / mutation.path
    original_text = path.read_text(encoding="utf-8")
    occurrences = original_text.count(mutation.original)
    if occurrences != 1:
        return {
            "id": mutation.mutation_id,
            "path": mutation.path,
            "status": "error",
            "detail": f"se esperaban 1 coincidencia y se encontraron {occurrences}",
            "duration_seconds": 0.0,
        }
    _ACTIVE_RESTORE = (path, original_text)
    path.write_text(original_text.replace(mutation.original, mutation.replacement, 1), encoding="utf-8")
    started = time.monotonic()
    try:
        env = os.environ.copy()
        env.update({"PYTHONPATH": "src:.:tests/python", "PYTHONDONTWRITEBYTECODE": "1"})
        tests_by_area = {
            "src/homelab/config_validation.py": [
                "tests/python/test_config_state.py",
                "tests/python/test_configuration_closure.py",
            ],
            "src/homelab/config_migrations.py": [
                "tests/python/test_config_state.py",
                "tests/python/test_configuration_closure.py",
            ],
            "src/homelab/db/unit_of_work.py": [
                "tests/python/test_database_closure.py",
                "tests/python/test_operation_workflows.py",
            ],
            "src/homelab/planning/planner.py": [
                "tests/python/test_catalog_planner.py",
                "tests/python/test_new_application_layers.py",
                "tests/python/test_refactorization_core.py",
            ],
            "src/homelab/importer/source.py": ["tests/python/test_import_compose.py", "tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/parser.py": ["tests/python/test_import_compose.py", "tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/analyzer.py": ["tests/python/test_import_compose.py", "tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/wizard.py": ["tests/python/test_import_compose.py", "tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/generator.py": ["tests/python/test_import_compose.py", "tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/rules.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/env_files.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/sessions.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/cache.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/typed_compose.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/service.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/associated_files.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/backup_strategies.py": ["tests/python/test_nidoops_v6.py"],
            "src/homelab/importer/performance.py": ["tests/python/test_nidoops_v6.py"],
        }
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests_by_area[mutation.path]]
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
            output = (stdout + "\n" + stderr).strip()
            return {
                "id": mutation.mutation_id,
                "path": mutation.path,
                "status": "killed",
                "returncode": 124,
                "duration_seconds": round(time.monotonic() - started, 3),
                "output_tail": output[-4000:],
                "detail": "timeout",
            }
        status = "survived" if process.returncode == 0 else "killed"
        output = (stdout + "\n" + stderr).strip()
        return {
            "id": mutation.mutation_id,
            "path": mutation.path,
            "status": status,
            "returncode": process.returncode,
            "duration_seconds": round(time.monotonic() - started, 3),
            "output_tail": output[-4000:],
        }
    finally:
        path.write_text(original_text, encoding="utf-8")
        _ACTIVE_RESTORE = None


def main() -> int:
    args = parse_args()
    start = max(0, min(args.start_index, len(MUTATIONS)))
    selected = MUTATIONS[start : start + max(0, args.max_mutants)]
    results: list[dict[str, object]] = []
    for index, mutation in enumerate(selected, start=1):
        print(f"[{index}/{len(selected)}] {mutation.mutation_id}", flush=True)
        result = run_mutation(mutation, args.timeout)
        results.append(result)
        print(f"  -> {result['status']}", flush=True)
    killed = sum(result["status"] == "killed" for result in results)
    survived = sum(result["status"] == "survived" for result in results)
    errors = sum(result["status"] == "error" for result in results)
    score = (100.0 * killed / (killed + survived)) if killed + survived else 0.0
    report = {
        "tool": "NidoOps deterministic mutation runner",
        "scope": sorted({mutation.path for mutation in selected}),
        "total": len(results),
        "killed": killed,
        "survived": survived,
        "errors": errors,
        "score_percent": round(score, 2),
        "mutations": results,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("total", "killed", "survived", "errors", "score_percent")}, ensure_ascii=False))
    return 0 if survived == 0 and errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
