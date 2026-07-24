#!/usr/bin/env bash
set -Eeuo pipefail

SELF="$(readlink -f -- "${BASH_SOURCE[0]}")"
ROOT="$(cd -- "$(dirname -- "$SELF")" && pwd)"
export HOMELAB_ROOT="$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

if (( EUID == 0 )); then
  case " ${*:-} " in
    *" internal duckdns-update "*) ;;
    *) printf 'Ejecuta homelab como usuario normal, sin sudo.\n' >&2; exit 1 ;;
  esac
fi

if [[ -x "$ROOT/venv/bin/python" ]]; then
  PYTHON="$ROOT/venv/bin/python"
elif [[ -x "$ROOT/.venv/bin/python" ]]; then
  PYTHON="$ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1   && python3 -c 'import httpx,jsonschema,packaging,yaml,rich' >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
else
  exec "$ROOT/bootstrap.sh" "$@"
fi

exec "$PYTHON" -m homelab "$@"
