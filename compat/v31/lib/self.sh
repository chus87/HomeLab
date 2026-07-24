#!/usr/bin/env bash

runtime_base(){ printf '%s' "${HOMELAB_RUNTIME_BASE:-/opt/homelab-installer}"; }
runtime_bin(){ printf '%s' "${HOMELAB_RUNTIME_BIN:-/usr/local/bin/homelab}"; }
runtime_current(){ printf '%s/current' "$(runtime_base)"; }

runtime_source_id(){
  local sums
  if [[ -f "$HOMELAB_ROOT/SHA256SUMS.txt" ]]; then
    sums=$(sha256sum "$HOMELAB_ROOT/SHA256SUMS.txt" | awk '{print substr($1,1,12)}')
  else
    sums=$(find "$HOMELAB_ROOT" -type f -not -path '*/dist/*' -print0 | sort -z | xargs -0 sha256sum | sha256sum | awk '{print substr($1,1,12)}')
  fi
  printf '%s-%s' "$HOMELAB_VERSION" "$sums"
}

verify_source_tree(){
  if [[ -f "$HOMELAB_ROOT/SHA256SUMS.txt" ]]; then
    (cd "$HOMELAB_ROOT" && sha256sum -c SHA256SUMS.txt >/dev/null) || \
      die 'El árbol de origen no coincide con SHA256SUMS.txt. Usa una release limpia o vuelve a empaquetar.'
  fi
  python3 "$HOMELAB_ROOT/tools/validate.py" >/dev/null
  find "$HOMELAB_ROOT" -type f -name '*.sh' -print0 | xargs -0 -n1 bash -n
}

install_runtime_copy(){
  local base releases release_id target staged current_target
  verify_source_tree
  base=$(runtime_base); releases="$base/releases"; release_id=$(runtime_source_id)
  target="$releases/$release_id"; staged="$releases/.${release_id}.new.$$"
  sudo -v
  as_root install -d -m 0755 "$releases"
  if [[ -d "$target" ]]; then
    ok "La release ya existe en $target. Se reutilizará."
  else
    as_root rm -rf "$staged"
    as_root install -d -m 0755 "$staged"
    as_root cp -a "$HOMELAB_ROOT/." "$staged/"
    as_root rm -rf "$staged/dist" "$staged/.git" 2>/dev/null || true
    as_root find "$staged" -type d -exec chmod 0755 {} +
    as_root find "$staged" -type f -name '*.sh' -exec chmod 0755 {} +
    as_root python3 "$staged/tools/validate.py" >/dev/null
    as_root mv "$staged" "$target"
  fi

  current_target=$(readlink -f "$base/current" 2>/dev/null || true)
  if [[ -n "$current_target" && "$current_target" != "$target" && -d "$current_target" ]]; then
    as_root ln -sfn "$current_target" "$base/previous.new"
    as_root mv -Tf "$base/previous.new" "$base/previous"
  fi
  as_root ln -sfn "$target" "$base/current.new"
  as_root mv -Tf "$base/current.new" "$base/current"
  as_root ln -sfn "$base/current/homelab.sh" "$(runtime_bin)"
  ok "Runtime $HOMELAB_VERSION instalado en $target."
}

self_status(){
  local base current previous
  base=$(runtime_base)
  current=$(readlink -f "$base/current" 2>/dev/null || true)
  previous=$(readlink -f "$base/previous" 2>/dev/null || true)
  printf 'Versión ejecutada: %s\nRuntime actual: %s\nRuntime anterior: %s\n' \
    "$HOMELAB_VERSION" "${current:-no instalado}" "${previous:-no disponible}"
}

self_rollback(){
  local base current previous tmp
  base=$(runtime_base); current=$(readlink -f "$base/current" 2>/dev/null || true); previous=$(readlink -f "$base/previous" 2>/dev/null || true)
  [[ -n "$previous" && -d "$previous" ]] || die 'No existe una versión anterior para recuperar.'
  confirm "¿Cambiar el runtime actual por $previous?" N || return 0
  sudo -v
  as_root ln -sfn "$previous" "$base/current.new"
  as_root mv -Tf "$base/current.new" "$base/current"
  if [[ -n "$current" && -d "$current" ]]; then
    as_root ln -sfn "$current" "$base/previous.new"
    as_root mv -Tf "$base/previous.new" "$base/previous"
  fi
  as_root ln -sfn "$base/current/homelab.sh" "$(runtime_bin)"
  ok "Runtime recuperado: $previous"
}

self_prune(){
  local keep=${1:-3} base current previous path
  [[ "$keep" =~ ^[1-9][0-9]*$ ]] || die 'La retención debe ser un entero positivo.'
  base=$(runtime_base); current=$(readlink -f "$base/current" 2>/dev/null || true); previous=$(readlink -f "$base/previous" 2>/dev/null || true)
  mapfile -t releases < <(find "$base/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' 2>/dev/null | sort -nr | awk '{print $2}')
  local count=0
  for path in "${releases[@]}"; do
    [[ "$path" == "$current" || "$path" == "$previous" ]] && continue
    count=$((count+1))
    (( count <= keep )) && continue
    as_root rm -rf "$path"
  done
}

self_verify(){
  local current
  current=$(readlink -f "$(runtime_current)" 2>/dev/null || true)
  [[ -n "$current" && -d "$current" ]] || die 'No hay runtime instalado.'
  [[ -f "$current/SHA256SUMS.txt" ]] || die 'El runtime no contiene SHA256SUMS.txt.'
  (cd "$current" && sha256sum -c SHA256SUMS.txt >/dev/null)
  python3 "$current/tools/validate.py" >/dev/null
  find "$current" -type f -name '*.sh' -print0 | xargs -0 -n1 bash -n
  ok "Runtime verificado: $current"
}

cmd_self(){
  local action=${1:-status}; shift || true
  case "$action" in
    install) install_runtime_copy ;;
    status) self_status ;;
    rollback) self_rollback ;;
    prune) self_prune "${1:-3}" ;;
    verify) self_verify ;;
    *) die 'Uso: homelab self install|status|rollback|prune [N]|verify' ;;
  esac
}

cmd_install_self(){ cmd_self install; }
