#!/usr/bin/env python3
"""Comprobaciones estáticas mínimas disponibles sin dependencias externas.

No sustituye a Ruff, Mypy, Vulture, Bandit, Radon ni Xenon. Su objetivo es
impedir que una validación básica pase por alto regresiones arquitectónicas
claras cuando esas herramientas no están instaladas.
"""

from __future__ import annotations

import argparse
import ast
import re
from dataclasses import dataclass
from pathlib import Path

ROOTS = (Path("src/homelab"),)
ANY_LIMIT = 25
MAX_COMPLEXITY = 25
ALLOWED_BASE_EXCEPTION = {
    Path("src/homelab/runner.py"),
    Path("src/homelab/operations/apply.py"),
    Path("src/homelab/operations/apply/executor.py"),
    Path("src/homelab/operations/backup.py"),
    Path("src/homelab/operations/domains.py"),
    Path("src/homelab/operations/domains/manager.py"),
    Path("src/homelab/process_execution.py"),
    Path("src/homelab/operations/history.py"),
    Path("src/homelab/operations/restore.py"),
    Path("src/homelab/importer/generator.py"),
    Path("src/homelab/db/connection.py"),
    Path("src/homelab/commands/development.py"),
}


@dataclass(frozen=True, slots=True)
class Issue:
    path: Path
    line: int
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def _complexity(node: ast.AST) -> int:
    branches = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.Try,
        ast.IfExp,
        ast.Match,
        ast.comprehension,
    )
    score = 1
    for child in ast.walk(node):
        if isinstance(child, branches):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(1, len(child.values) - 1)
    return score


def _exception_name(node: ast.expr | None) -> str:
    if node is None:
        return "bare"
    if isinstance(node, ast.Name):
        return node.id
    return ast.unparse(node)


def _source_files(root: Path) -> tuple[Path, ...]:
    files: list[Path] = []
    for base in ROOTS:
        target = root / base
        if target.exists():
            files.extend(path for path in target.rglob("*.py") if "__pycache__" not in path.parts)
    return tuple(sorted(files))


def inspect_file(root: Path, path: Path) -> list[Issue]:
    relative = path.relative_to(root)
    text = path.read_text(encoding="utf-8")
    issues: list[Issue] = []
    try:
        tree = ast.parse(text, filename=str(relative))
    except SyntaxError as exc:
        return [Issue(relative, exc.lineno or 1, f"sintaxis inválida: {exc.msg}")]

    seen_runtime_statement = False
    for statement in tree.body:
        is_import = isinstance(statement, (ast.Import, ast.ImportFrom))
        is_docstring = (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        )
        if is_import and seen_runtime_statement:
            issues.append(Issue(relative, statement.lineno, "import fuera de la cabecera del módulo"))
        elif not is_import and not is_docstring:
            seen_runtime_statement = True

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            score = _complexity(node)
            if score > MAX_COMPLEXITY:
                issues.append(
                    Issue(
                        relative,
                        node.lineno,
                        f"complejidad aproximada {score} > {MAX_COMPLEXITY} en {node.name}",
                    )
                )
        elif isinstance(node, ast.ExceptHandler):
            name = _exception_name(node.type)
            if name == "bare":
                issues.append(Issue(relative, node.lineno, "captura bare except no permitida"))
            if name == "BaseException" and relative not in ALLOWED_BASE_EXCEPTION:
                issues.append(Issue(relative, node.lineno, "captura BaseException fuera de una frontera transaccional"))
            if name in {"Exception", "BaseException", "bare"} and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                issues.append(Issue(relative, node.lineno, "excepción amplia silenciada"))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "commit" and relative.parts[:4] == ("src", "homelab", "db", "repositories"):
                owner = ast.unparse(node.func.value)
                if owner not in {"uow", "unit_of_work"}:
                    issues.append(Issue(relative, node.lineno, "commit directo dentro de un repositorio"))

    for line_number, line in enumerate(text.splitlines(), 1):
        if re.search(r"CAMBIOS_FASE_|VALIDACION_FASE_|INFORME_FASE_", line):
            issues.append(Issue(relative, line_number, "referencia obsoleta a fases de trabajo"))
        if re.search(r"except\s+Exception\s*:\s*pass\b", line):
            issues.append(Issue(relative, line_number, "excepción amplia silenciada en una línea"))
    return issues


def inspect_repository(root: Path) -> list[Issue]:
    issues: list[Issue] = []
    any_count = 0
    for path in _source_files(root):
        text = path.read_text(encoding="utf-8")
        any_count += len(re.findall(r"\bAny\b", text))
        issues.extend(inspect_file(root, path))
    if any_count > ANY_LIMIT:
        issues.append(Issue(Path("src/homelab"), 1, f"usos de Any: {any_count} > {ANY_LIMIT}"))
    return sorted(issues, key=lambda item: (str(item.path), item.line, item.message))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path.cwd())
    args = parser.parse_args()
    issues = inspect_repository(args.root.resolve())
    if issues:
        for issue in issues:
            print(issue.render())
        return 1
    print("Calidad estática básica: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
