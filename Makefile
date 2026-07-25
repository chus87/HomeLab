SHELL := /bin/bash
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: help syntax lint verify-locks sbom supply-chain reproducible test-unit test-coverage test-resilience test-modules test-integration validate test docs package verify clean

help:
	@printf '%s\n' 'make syntax | lint | verify-locks | sbom | supply-chain | reproducible | test-unit | test-coverage | test-resilience | test-modules | test-integration | validate | docs | package | clean'

syntax:
	find . -type f -name '*.sh' -not -path './dist/*' -print0 | xargs -0 -n1 bash -n
	bash -n homelab
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; PYTHONPYCACHEPREFIX="$$tmp" PYTHONPATH=src:. python3 -m compileall -q src tools tests/python
	PYTHONPATH=src:. python3 tools/validate.py
	python3 tools/check_docs.py
	python3 tools/check_repository.py
	python3 tools/verify_dependency_lock.py
	python3 tools/check_action_pins.py

verify-locks:
	python3 tools/verify_dependency_lock.py
	python3 tools/check_action_pins.py

sbom: verify-locks
	python3 tools/generate_sbom.py --output-dir dist

supply-chain: sbom
	python3 tools/verify_supply_chain.py

reproducible: supply-chain
	python3 tools/check_reproducible.py

lint: syntax
	@if command -v shellcheck >/dev/null; then find . -type f -name '*.sh' -not -path './dist/*' -print0 | xargs -0 shellcheck --severity=warning -x; else echo 'AVISO: shellcheck no está instalado'; fi
	@if command -v ruff >/dev/null; then ruff check src tools tests/python; else echo 'AVISO: ruff no está instalado'; fi
	@if command -v mypy >/dev/null; then mypy src/homelab; else echo 'AVISO: mypy no está instalado'; fi
	@if command -v yamllint >/dev/null; then yamllint -c .yamllint .github apps templates; else echo 'AVISO: yamllint no está instalado'; fi

# Pruebas rápidas de todo el núcleo.
test-unit: syntax
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. python3 -m pytest -q -p no:cacheprovider tests/python

test-coverage: syntax
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE="$$tmp/.coverage" PYTHONPATH=src:. python3 -m pytest -q -p no:cacheprovider --cov=homelab --cov-branch --cov-report=term-missing --cov-report=xml --cov-report=json --cov-report=html --cov-fail-under=70 tests/python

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
	find . -type d \( -name '__pycache__' -o -name '.pytest_cache' -o -name '.mypy_cache' -o -name '.ruff_cache' -o -name '*.egg-info' \) -prune -exec rm -rf {} +
	find . -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '.coverage' -o -name 'coverage.xml' \) -delete
	rm -rf build dist htmlcov
