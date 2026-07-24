#!/usr/bin/env bash

HOMELAB_VALIDATE_EVERY_WRITE="${HOMELAB_VALIDATE_EVERY_WRITE:-0}"

safe_runtime_file(){
  local file=$1
  [[ ! -L "$file" ]] || die "Se rechaza un enlace simbólico como fichero gestionado: $file"
}

schema_for_runtime_file(){
  case "$1" in
    "$CONFIG_FILE") printf '%s' "$HOMELAB_ROOT/schemas/config.schema.json" ;;
    "$STATE_FILE") printf '%s' "$HOMELAB_ROOT/schemas/state.schema.json" ;;
    "$LOCK_FILE") printf '%s' "$HOMELAB_ROOT/schemas/lock.schema.json" ;;
    *) return 1 ;;
  esac
}

init_config(){
  safe_runtime_file "$CONFIG_FILE"
  if [[ ! -s "$CONFIG_FILE" ]]; then
    jq -n --arg home "$CALLING_HOME" --arg user "$CALLING_USER" '{
      schema_version:3,
      user:$user,
      timezone:"Europe/Madrid",
      local_root:($home+"/dockers"),
      admin:{user:"admin",email:""},
      storage:{mode:"auto",active_backend:"unknown",pinned:false,nas_mount:"",nas_root:"",backup_root:""},
      backup:{backend:"filesystem",restic_repository:"",restic_password_file:"",verify_after_backup:true},
      network:{server_ip:"",proxy_name:"proxy",proxy_subnet:"172.30.0.0/24",lan_subnet:""},
      duckdns:{base_domain:"",enabled:false},
      schedules:{backup_days:["Tue","Fri"],backup_time:"03:00",system_update_day:"Sun",system_update_time:"04:00",retention:3},
      apps:{}
    }' > "$CONFIG_FILE"
    chmod 600 "$CONFIG_FILE"
  fi
  migrate_config
  validate_runtime_json "$CONFIG_FILE" "$HOMELAB_ROOT/schemas/config.schema.json"
}

migrate_config(){
  local version tmp backup
  version=$(jq -r '.schema_version // 1' "$CONFIG_FILE" 2>/dev/null || echo 1)
  [[ "$version" =~ ^[0-9]+$ ]] || die 'schema_version de config.json no válida.'
  (( version <= 3 )) || die "La configuración usa un esquema futuro ($version). Actualiza el instalador."
  backup="$CONFIG_FILE.before-v3.1-$(date +%Y%m%d-%H%M%S)"
  if (( version < 3 )); then cp -a "$CONFIG_FILE" "$backup"; fi
  tmp=$(mktemp --tmpdir="$(dirname "$CONFIG_FILE")" '.config.json.XXXXXX')
  jq '
    .schema_version=3
    | .user=(.user // env.USER // "homelab")
    | .timezone=(.timezone // "Europe/Madrid")
    | .admin=(.admin // {user:"admin",email:""})
    | .storage=(.storage // {})
    | .storage.mode=(.storage.mode // "auto")
    | .storage.active_backend=(.storage.active_backend // "unknown")
    | .storage.pinned=(.storage.pinned // ((.storage.active_backend // "unknown") != "unknown"))
    | .storage.nas_mount=(.storage.nas_mount // "")
    | .storage.nas_root=(.storage.nas_root // "")
    | .storage.backup_root=(.storage.backup_root // "")
    | .backup=(.backup // {})
    | .backup.backend=(.backup.backend // "filesystem")
    | .backup.restic_repository=(.backup.restic_repository // "")
    | .backup.restic_password_file=(.backup.restic_password_file // "")
    | .backup.verify_after_backup=(.backup.verify_after_backup // true)
    | .network=(.network // {})
    | .network.proxy_name=(.network.proxy_name // "proxy")
    | .network.proxy_subnet=(.network.proxy_subnet // "172.30.0.0/24")
    | .network.server_ip=(.network.server_ip // "")
    | .network.lan_subnet=(.network.lan_subnet // "")
    | .duckdns=(.duckdns // {})
    | .duckdns.base_domain=(.duckdns.base_domain // "")
    | .duckdns.enabled=(.duckdns.enabled // false)
    | .schedules=(.schedules // {})
    | .schedules.backup_days=(.schedules.backup_days // ["Tue","Fri"])
    | .schedules.backup_time=(.schedules.backup_time // "03:00")
    | .schedules.system_update_day=(.schedules.system_update_day // "Sun")
    | .schedules.system_update_time=(.schedules.system_update_time // "04:00")
    | .schedules.retention=(.schedules.retention // 3)
    | .apps=(.apps // {})
  ' "$CONFIG_FILE" > "$tmp"
  validate_runtime_json "$tmp" "$HOMELAB_ROOT/schemas/config.schema.json"
  chmod 600 "$tmp"; mv -f "$tmp" "$CONFIG_FILE"
  if (( version < 3 )); then info "Configuración migrada al esquema 3. Copia: $backup"; fi
}

init_state(){
  safe_runtime_file "$STATE_FILE"; safe_runtime_file "$LOCK_FILE"
  if [[ ! -s "$STATE_FILE" ]]; then
    jq -n '{schema_version:3,installed:{},managed:{proxy_hosts:{},dns_domains:[]},run:{in_progress:false,current_app:null,steps:{},last_success:null,last_error:null},nas:{available:false,checked_at:null,last_change:null,stopped_apps:[]}}' > "$STATE_FILE"
    chmod 600 "$STATE_FILE"
  fi
  if [[ ! -s "$LOCK_FILE" ]]; then
    jq -n '{schema_version:3,generated_at:null,installer_version:null,apps:{}}' > "$LOCK_FILE"
    chmod 600 "$LOCK_FILE"
  fi
  migrate_state
  validate_runtime_json "$STATE_FILE" "$HOMELAB_ROOT/schemas/state.schema.json"
  validate_runtime_json "$LOCK_FILE" "$HOMELAB_ROOT/schemas/lock.schema.json"
}

migrate_state(){
  local state_version lock_version tmp backup
  state_version=$(jq -r '.schema_version // 1' "$STATE_FILE" 2>/dev/null || echo 1)
  lock_version=$(jq -r '.schema_version // 1' "$LOCK_FILE" 2>/dev/null || echo 1)
  (( state_version <= 3 && lock_version <= 3 )) || die 'El estado usa un esquema futuro.'
  if (( state_version < 3 )); then backup="$STATE_FILE.before-v3.1-$(date +%Y%m%d-%H%M%S)"; cp -a "$STATE_FILE" "$backup"; fi
  tmp=$(mktemp --tmpdir="$(dirname "$STATE_FILE")" '.state.json.XXXXXX')
  jq '
    .schema_version=3
    | .installed=(.installed // {})
    | .managed=(.managed // {proxy_hosts:{},dns_domains:[]})
    | .managed.proxy_hosts=(.managed.proxy_hosts // {})
    | .managed.dns_domains=(.managed.dns_domains // [])
    | .run=(.run // {})
    | .run.in_progress=(.run.in_progress // false)
    | .run.current_app=(.run.current_app // null)
    | .run.steps=(.run.steps // {})
    | .run.last_success=(.run.last_success // null)
    | .run.last_error=(.run.last_error // null)
    | .nas=(.nas // {})
    | .nas.available=(.nas.available // false)
    | .nas.checked_at=(.nas.checked_at // null)
    | .nas.last_change=(.nas.last_change // null)
    | .nas.stopped_apps=(.nas.stopped_apps // [])
  ' "$STATE_FILE" > "$tmp"
  validate_runtime_json "$tmp" "$HOMELAB_ROOT/schemas/state.schema.json"
  chmod 600 "$tmp"; mv -f "$tmp" "$STATE_FILE"

  tmp=$(mktemp --tmpdir="$(dirname "$LOCK_FILE")" '.lock.json.XXXXXX')
  jq '
    .schema_version=3
    | .installer_version=(.installer_version // null)
    | .generated_at=(.generated_at // null)
    | .apps=(.apps // {})
    | .apps |= with_entries(
        .value.images = ((.value.images // []) | map(
          if type == "string" then {service:"",reference:.,resolved:.,image_id:""} else . end
        ))
      )
  ' "$LOCK_FILE" > "$tmp"
  validate_runtime_json "$tmp" "$HOMELAB_ROOT/schemas/lock.schema.json"
  chmod 600 "$tmp"; mv -f "$tmp" "$LOCK_FILE"
  if (( state_version < 3 || lock_version < 3 )); then info 'Estado y bloqueo de versiones migrados al esquema 3.'; fi
}

validate_runtime_json(){
  local file=$1 schema=$2
  python3 - "$file" "$schema" <<'PY'
import json
import sys
import jsonschema

file_name, schema_name = sys.argv[1:3]
with open(file_name, encoding="utf-8") as handle:
    data = json.load(handle)
with open(schema_name, encoding="utf-8") as handle:
    schema = json.load(handle)
jsonschema.Draft202012Validator(schema).validate(data)
PY
}

json_update(){
  local file=$1 filter=$2; shift 2
  local lock="${file}.lock" tmp schema lock_fd
  safe_runtime_file "$file"; safe_runtime_file "$lock"
  exec {lock_fd}>"$lock"
  flock -w 30 "$lock_fd" || { exec {lock_fd}>&-; die "No se pudo bloquear $file"; }
  tmp=$(mktemp --tmpdir="$(dirname "$file")" ".$(basename "$file").XXXXXX")
  if ! jq "$@" "$filter" "$file" > "$tmp"; then
    rm -f "$tmp"; flock -u "$lock_fd" || true; exec {lock_fd}>&-; return 1
  fi
  jq -e . "$tmp" >/dev/null
  if [[ "$HOMELAB_VALIDATE_EVERY_WRITE" == 1 ]] && schema=$(schema_for_runtime_file "$file" 2>/dev/null); then
    validate_runtime_json "$tmp" "$schema"
  fi
  chmod 600 "$tmp"; mv -f "$tmp" "$file"
  flock -u "$lock_fd" || true
  exec {lock_fd}>&-
}

config_get(){ jq -r "$1 // empty" "$CONFIG_FILE"; }
config_set(){ local filter=$1; shift; json_update "$CONFIG_FILE" "$filter" "$@"; }
state_get(){ jq -r "$1 // empty" "$STATE_FILE"; }
state_set(){ local filter=$1; shift; json_update "$STATE_FILE" "$filter" "$@"; }
lock_set(){ local filter=$1; shift; json_update "$LOCK_FILE" "$filter" "$@"; }

validate_runtime_state(){
  validate_runtime_json "$CONFIG_FILE" "$HOMELAB_ROOT/schemas/config.schema.json"
  validate_runtime_json "$STATE_FILE" "$HOMELAB_ROOT/schemas/state.schema.json"
  validate_runtime_json "$LOCK_FILE" "$HOMELAB_ROOT/schemas/lock.schema.json"
}

secret_file(){ printf '%s/%s.env' "$SECRETS_DIR" "$1"; }
secret_get(){
  local app=$1 key=$2 length=${3:-36} file value lock_fd
  file=$(secret_file "$app"); safe_runtime_file "$file"
  touch "$file"; chmod 600 "$file"
  exec {lock_fd}>"$file.lock"; flock -w 30 "$lock_fd" || { exec {lock_fd}>&-; die "No se pudo bloquear el secreto de $app"; }
  value=$(awk -F= -v k="$key" '$1==k{sub(/^[^=]*=/,"");print;exit}' "$file")
  if [[ -z "$value" ]]; then value=$(random_secret "$length"); printf '%s=%s\n' "$key" "$value" >> "$file"; fi
  flock -u "$lock_fd" || true; exec {lock_fd}>&-
  printf '%s' "$value"
}

secret_set(){
  local app=$1 key=$2 value=$3 file tmp lock_fd
  file=$(secret_file "$app"); safe_runtime_file "$file"; touch "$file"; chmod 600 "$file"
  exec {lock_fd}>"$file.lock"; flock -w 30 "$lock_fd" || { exec {lock_fd}>&-; die "No se pudo bloquear el secreto de $app"; }
  tmp=$(mktemp --tmpdir="$SECRETS_DIR" '.secret.XXXXXX')
  awk -F= -v k="$key" '$1!=k' "$file" > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  chmod 600 "$tmp"; mv -f "$tmp" "$file"
  flock -u "$lock_fd" || true; exec {lock_fd}>&-
}

state_record_step(){
  local app=$1 step=$2 status=$3 detail=${4:-}
  state_set '.run.current_app=$app | .run.steps[$app][$step]={status:$status,detail:$detail,time:$time}' \
    --arg app "$app" --arg step "$step" --arg status "$status" --arg detail "$detail" --arg time "$(date --iso-8601=seconds)"
  journal step "$step:$status${detail:+ - $detail}" "$app"
}
