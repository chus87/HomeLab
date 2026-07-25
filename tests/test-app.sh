#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
APP=${1:-}
MODE=${2:-local}
[[ -n "$APP" ]] || { echo 'Uso: test-app.sh APP [local|hybrid]' >&2; exit 2; }
[[ "$MODE" == local || "$MODE" == hybrid ]] || { echo 'Modo no válido' >&2; exit 2; }
exec env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/src" HOMELAB_ROOT="$ROOT" python3 "$ROOT/tests/python/module_simulation.py" "$APP" "$MODE"
