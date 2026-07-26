SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

QUALITY_TOOLS := shellcheck ruff mypy yamllint vulture bandit radon xenon

.PHONY: help syntax quality-tools lint lint-available verify-locks sbom supply-chain reproducible test-unit test-coverage test-resilience test-modules test-integration validate validate-local test docs package verify clean mutation

help:
	@printf '%s\n' 'make syntax | lint | lint-available | verify-locks | sbom | supply-chain | reproducible | test-unit | test-coverage | test-resilience | test-modules | test-integration | validate | validate-local | mutation | docs | package | clean'

syntax:
	find . -type f -name '*.sh' -not -path './dist/*' -print0 | xargs -0 -r -n1 bash -n
	bash -n homelab
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; PYTHONPYCACHEPREFIX="$$tmp" PYTHONPATH=src:. python3 -m compileall -q src tools tests/python
	PYTHONPATH=src:. python3 tools/validate.py
	PYTHONPATH=src:. python3 tools/static_quality.py
	python3 tools/check_docs.py
	python3 tools/check_repository.py --ignore-runtime-artifacts
	python3 tools/verify_dependency_lock.py
	python3 tools/check_action_pins.py

quality-tools:
	@missing=(); for tool in $(QUALITY_TOOLS); do command -v "$$tool" >/dev/null || missing+=("$$tool"); done; \
	if ((${#missing[@]})); then printf 'FALTAN herramientas obligatorias: %s\n' "$${missing[*]}" >&2; printf '%s\n' 'Instala las dependencias de calidad con: python -m pip install -r requirements-quality.txt' >&2; exit 1; fi

verify-locks:
	python3 tools/verify_dependency_lock.py
	python3 tools/check_action_pins.py

sbom: verify-locks
	python3 tools/generate_sbom.py --output-dir dist

supply-chain: sbom
	python3 tools/verify_supply_chain.py

reproducible: supply-chain
	python3 tools/check_reproducible.py

lint: syntax quality-tools
	find . -type f -name '*.sh' -not -path './dist/*' -print0 | xargs -0 -r shellcheck --severity=warning -x
	ruff check src tools tests/python
	ruff format --check src tools tests/python
	mypy src/homelab
	yamllint -c .yamllint .github apps templates
	vulture src tools --min-confidence 90
	bandit -q -r src/homelab -x tests
	radon cc src/homelab -s -a
	xenon --max-absolute B --max-modules B --max-average A src/homelab

# Validación útil en entornos restringidos; nunca sustituye a `make lint` en CI.
lint-available: syntax
	@for command in \
		"shellcheck:find . -type f -name '*.sh' -not -path './dist/*' -print0 | xargs -0 -r shellcheck --severity=warning -x" \
		"ruff:ruff check src tools tests/python && ruff format --check src tools tests/python" \
		"mypy:mypy src/homelab" \
		"yamllint:yamllint -c .yamllint .github apps templates" \
		"vulture:vulture src tools --min-confidence 90" \
		"bandit:bandit -q -r src/homelab -x tests" \
		"radon:radon cc src/homelab -s -a" \
		"xenon:xenon --max-absolute B --max-modules B --max-average A src/homelab"; do \
		tool=$${command%%:*}; body=$${command#*:}; \
		if command -v "$$tool" >/dev/null; then bash -c "$$body"; else echo "NO EJECUTADO: $$tool no está instalado"; fi; \
	done

# Pruebas rápidas de todo el núcleo.
test-unit: syntax
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 -m pytest -q -p no:cacheprovider tests/python

test-coverage: syntax
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE="$$tmp/.coverage" PYTHONPATH=src:. python3 -m pytest -q -p no:cacheprovider --cov=homelab --cov-branch --cov-report=term-missing --cov-report=xml:"$$tmp/coverage.xml" --cov-report=json:"$$tmp/coverage.json" --cov-report=html:"$$tmp/htmlcov" --cov-fail-under=100 tests/python

# Regresiones de operaciones destructivas, rollback y reanudación.
test-resilience: syntax
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 -m pytest -q -p no:cacheprovider \
		tests/python/test_apply_integrity.py \
		tests/python/test_resilience.py \
		tests/python/test_operation_workflows.py

test-modules: syntax
	@for app in $$(PYTHONPATH=src python3 -c 'from pathlib import Path; from homelab.catalog import Catalog; print(" ".join(Catalog(Path("apps")).load().active()))'); do ./tests/test-app.sh $$app local; ./tests/test-app.sh $$app hybrid; done

test-integration: syntax
	./tests/validate.sh integration

validate: lint supply-chain
	./tests/validate.sh all

validate-local: lint-available supply-chain
	./tests/validate.sh all

mutation:
	@tmp=$$(mktemp); trap 'rm -f "$$tmp"' EXIT; PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 tools/run_mutations.py --report "$$tmp"; python3 -c 'import json,sys; data=json.load(open(sys.argv[1], encoding="utf-8")); print(f"Mutation score: {data[\"score_percent\"]:.2f}% ({data[\"killed\"]}/{data[\"total\"]})")' "$$tmp"

# `test` es deliberadamente estricto.
test: validate

docs:
	python3 tools/generate_docs.py
	python3 tools/check_docs.py

package: validate docs
	python3 tools/check_reproducible.py
	python3 tools/verify_release.py dist/homelab-installer-$$(cat VERSION).zip
	python3 tools/verify_release.py dist/homelab-installer-$$(cat VERSION).tar.gz
	python3 tools/verify_supply_chain.py

verify:
	python3 tools/verify_release.py dist/homelab-installer-$$(cat VERSION).zip
	python3 tools/verify_release.py dist/homelab-installer-$$(cat VERSION).tar.gz
	python3 tools/verify_supply_chain.py

clean:
	find . -type d \( -name '__pycache__' -o -name '.pytest_cache' -o -name '.mypy_cache' -o -name '.ruff_cache' -o -name '.mutmut-cache' -o -name '*.egg-info' \) -prune -exec rm -rf {} +
	find . -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '.coverage' -o -name 'coverage.xml' -o -name 'coverage.json' \) -delete
	rm -rf build dist htmlcov mutants
