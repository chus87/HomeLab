#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
"$ROOT/tests/validate.sh"
python3 "$ROOT/tools/generate_docs.py" >/dev/null
mapfile -t archives < <(python3 "$ROOT/tools/build_release.py")
for archive in "${archives[@]}"; do
  python3 "$ROOT/tools/verify_release.py" "$archive"
done
printf 'Release creada y verificada en %s/dist\n' "$ROOT"
