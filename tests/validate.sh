#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SUITE=${1:-all}
TEST_TIMEOUT=${TEST_TIMEOUT:-300}
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
VALIDATION_TMP=$(mktemp -d -t homelab-validation.XXXXXXXX)
cleanup_validation() { rm -rf "$VALIDATION_TMP"; }
trap cleanup_validation EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

case "$SUITE" in fast|integration|all) ;; *) echo 'Uso: tests/validate.sh [fast|integration|all]' >&2; exit 2 ;; esac

printf '== Sintaxis Bash ==\n'
find "$ROOT" -type f -name '*.sh' -not -path '*/dist/*' -print0 | xargs -0 -n1 bash -n
bash -n "$ROOT/homelab"
bash -n "$ROOT/nidoops"

printf '== Python ==\n'
PYTHONPYCACHEPREFIX="$VALIDATION_TMP/pycache" python3 -m compileall -q "$ROOT/src" "$ROOT/tools" "$ROOT/tests/python"
python3 "$ROOT/tools/validate.py"
python3 "$ROOT/tools/check_docs.py"
python3 "$ROOT/tools/check_repository.py"
python3 "$ROOT/tools/verify_dependency_lock.py"
python3 "$ROOT/tools/check_action_pins.py"
python3 "$ROOT/tools/generate_sbom.py" --output-dir "$VALIDATION_TMP/sbom"
python3 "$ROOT/tools/verify_supply_chain.py"

printf '== Pruebas unitarias ==\n'
timeout --signal=TERM --kill-after=10s "${TEST_TIMEOUT}s" env PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE="$VALIDATION_TMP/.coverage" python3 -m pytest -q -p no:cacheprovider --cov=homelab --cov-branch --cov-report=term-missing --cov-fail-under=100 "$ROOT/tests/python"

if [[ "$SUITE" != fast ]]; then
  printf '== Simulación de módulos ==\n'
  mapfile -t apps < <(python3 - "$ROOT" <<'PY'
from pathlib import Path
import json,sys
root=Path(sys.argv[1])
items=[]
for path in root.glob('apps/*/app.json'):
 data=json.loads(path.read_text())
 if data.get('status')=='active': items.append((int(data.get('order',1000)),data['id']))
for _,app in sorted(items): print(app)
PY
)
  for app in "${apps[@]}"; do
    timeout --signal=TERM --kill-after=10s "${TEST_TIMEOUT}s" "$ROOT/tests/test-app.sh" "$app" local
    timeout --signal=TERM --kill-after=10s "${TEST_TIMEOUT}s" "$ROOT/tests/test-app.sh" "$app" hybrid
  done
fi

if [[ "$SUITE" == all ]]; then
  printf '== CLI limpia ==\n'
  tmp="$VALIDATION_TMP/cli"
  mkdir -p "$tmp"
  chmod 0777 "$VALIDATION_TMP" "$tmp"
  user=$(id -un)
  command_prefix=(env)
  if (( EUID == 0 )); then
    user=oai
    id "$user" >/dev/null 2>&1 || user=nobody
    command_prefix=(runuser -u "$user" -- env -u SUDO_USER USER="$user" LOGNAME="$user")
  fi
  timeout --signal=TERM --kill-after=10s "${TEST_TIMEOUT}s" "${command_prefix[@]}" HOME="$tmp" XDG_CONFIG_HOME="$tmp/.config" XDG_STATE_HOME="$tmp/.state" XDG_CACHE_HOME="$tmp/.cache" HOMELAB_CREDENTIALS_FILE="$tmp/credenciales.txt" HOMELAB_ROOT="$ROOT" PYTHONPATH="$ROOT/src" "$ROOT/nidoops" --json catalog >/dev/null
  timeout --signal=TERM --kill-after=10s "${TEST_TIMEOUT}s" "${command_prefix[@]}" HOME="$tmp" XDG_CONFIG_HOME="$tmp/.config" XDG_STATE_HOME="$tmp/.state" XDG_CACHE_HOME="$tmp/.cache" HOMELAB_CREDENTIALS_FILE="$tmp/credenciales.txt" HOMELAB_ROOT="$ROOT" PYTHONPATH="$ROOT/src" "$ROOT/nidoops" --json plan --save "$tmp/plan.json" >"$tmp/plan-output.json"
  python3 - "$tmp/plan.json" "$tmp/plan-output.json" <<'PY'
import json,sys
for path in sys.argv[1:]:
    json.load(open(path, encoding="utf-8"))
PY
  timeout --signal=TERM --kill-after=10s "${TEST_TIMEOUT}s" "${command_prefix[@]}" HOME="$tmp" XDG_CONFIG_HOME="$tmp/.config" XDG_STATE_HOME="$tmp/.state" XDG_CACHE_HOME="$tmp/.cache" HOMELAB_CREDENTIALS_FILE="$tmp/credenciales.txt" HOMELAB_ROOT="$ROOT" PYTHONPATH="$ROOT/src" "$ROOT/nidoops" --json operations list >/dev/null
fi

printf '\nValidación %s: correcta.\n' "$SUITE"
