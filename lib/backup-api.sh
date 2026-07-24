#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'
readonly HOMELAB_BACKUP_API_VERSION=4

bdocker(){ if docker info >/dev/null 2>&1; then docker "$@"; else sudo docker "$@"; fi; }
broot(){ if (( EUID == 0 )); then "$@"; else sudo -- "$@"; fi; }
bcompose(){
  local -a files=(-f compose.yaml)
  [[ -f "$APP_DIR/compose.lock.yaml" ]] && files+=(-f compose.lock.yaml)
  (cd "$APP_DIR" && bdocker compose "${files[@]}" "$@")
}
bproject_running(){ bcompose ps --status running -q 2>/dev/null | grep -q .; }
btar(){
  local source=$1 output=$2
  [[ -d "$source" ]] || return 0
  tar --xattrs --acls --numeric-owner -C "$source" -czf "$output" . 2>/dev/null ||     tar -C "$source" -czf "$output" .
}
brsync(){
  local source=$1 output=$2
  [[ -d "$source" ]] || return 0
  mkdir -p "$output"
  rsync -aHAX --delete --numeric-ids "$source/" "$output/" 2>/dev/null ||     rsync -aH --delete --numeric-ids --no-acls --no-xattrs "$source/" "$output/"
}
benv(){
  local key=$1
  python3 "$HOMELAB_ROOT/tools/runtime.py" dotenv-get "$APP_DIR/.env" "$key"
}
bstop(){ if bproject_running; then bcompose stop; export BACKUP_RESTART_REQUIRED=1; fi; }
brestart(){ if [[ "${BACKUP_RESTART_REQUIRED:-0}" == 1 ]]; then bcompose up -d --remove-orphans >/dev/null; export BACKUP_RESTART_REQUIRED=0; fi; }
bfatal(){ printf 'ERROR: %s\n' "$*" >&2; exit 1; }
bassert_file(){ [[ -s "$1" ]] || bfatal "Backup incompleto: falta $1"; }

bempty_dir(){
  local target=$1
  [[ -n "$target" && "$target" != / ]] || { echo 'Destino de restauración inseguro' >&2; exit 1; }
  python3 "$HOMELAB_ROOT/tools/safe_restore.py" target "$HOMELAB_APP_STORAGE_JSON" "$target"
  mkdir -p "$target"
  find "$target" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + 2>/dev/null ||     broot find "$target" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
}

buntar_restore(){
  local archive=$1 target=$2
  bassert_file "$archive"
  python3 "$HOMELAB_ROOT/tools/safe_restore.py" tar "$archive"
  bempty_dir "$target"
  tar --xattrs --acls --no-same-owner -C "$target" -xzf "$archive" 2>/dev/null ||     broot tar --xattrs --acls --same-owner -C "$target" -xzf "$archive"
}

brsync_restore(){
  local source=$1 target=$2
  [[ -d "$source" ]] || { echo "Backup incompleto: falta $source" >&2; exit 1; }
  python3 "$HOMELAB_ROOT/tools/safe_restore.py" tree "$source"
  python3 "$HOMELAB_ROOT/tools/safe_restore.py" target "$HOMELAB_APP_STORAGE_JSON" "$target"
  mkdir -p "$target"
  rsync -aHAX --delete --numeric-ids "$source/" "$target/" 2>/dev/null ||     rsync -aH --delete --numeric-ids --no-acls --no-xattrs "$source/" "$target/" 2>/dev/null ||     broot rsync -aHAX --delete --numeric-ids "$source/" "$target/"
}

bregister_external(){
  local label=$1 source=$2
  [[ -d "$source" ]] || return 0
  [[ -n "${BACKUP_EXTERNAL_FILE:-}" ]] || { echo 'BACKUP_EXTERNAL_FILE no definido' >&2; exit 1; }
  printf '%s\t%s\n' "$label" "$source" >> "$BACKUP_EXTERNAL_FILE"
}

bdata(){
  local label=$1 source=$2 output=$3
  if [[ "${HOMELAB_BACKUP_BACKEND:-filesystem}" == restic ]]; then
    bregister_external "$label" "$source"
  else
    brsync "$source" "$output"
  fi
}

brestore_tree(){
  local label=$1 bundled=$2 target=$3 original source
  original=$(jq -r --arg label "$label" '.external_paths[$label] // empty' "$RESTORE_SOURCE/manifest.json")
  if [[ -n "$original" && -n "${RESTORE_SNAPSHOT_ROOT:-}" ]]; then
    source=$(python3 "$HOMELAB_ROOT/tools/safe_restore.py" resolve "$RESTORE_SNAPSHOT_ROOT" "$original")
  else
    source="$bundled"
  fi
  brsync_restore "$source" "$target"
}
