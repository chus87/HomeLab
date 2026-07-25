#!/usr/bin/env bash
set -Eeuo pipefail

SELF="$(readlink -f -- "${BASH_SOURCE[0]}")"
ROOT="$(cd -- "$(dirname -- "$SELF")" && pwd)"
VENV="$ROOT/.venv"

if (( EUID == 0 )); then
  printf 'Ejecuta Homelab Installer como usuario normal, sin sudo.\n' >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  sudo apt-get update
  sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-venv python3-pip
fi

if ! python3 -m venv --help >/dev/null 2>&1; then
  sudo apt-get update
  sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv
fi

if [[ ! -x "$VENV/bin/python" ]]; then
  python3 -m venv "$VENV"
fi

"$VENV/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary=:all: --no-deps -r "$ROOT/requirements.lock"

export HOMELAB_ROOT="$ROOT"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
exec "$VENV/bin/python" -m homelab "$@"
