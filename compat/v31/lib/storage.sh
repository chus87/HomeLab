#!/usr/bin/env bash

network_mounts(){
  local data
  data=$(findmnt -J -t cifs,nfs,nfs4 -o TARGET,FSTYPE 2>/dev/null || true)
  [[ -n "$data" ]] || return 0
  jq -r '.filesystems[]? | [.target,.fstype] | @tsv' <<< "$data" | awk '!seen[$0]++'
}

active_network_mount(){
  local mount=$1 fs
  [[ -n "$mount" ]] || return 1
  if [[ "${HOMELAB_TEST_MODE:-0}" == 1 && -n "${HOMELAB_TEST_NETWORK_MOUNT:-}" && "$mount" == "$HOMELAB_TEST_NETWORK_MOUNT" ]]; then return 0; fi
  fs=$(findmnt -rn -T "$mount" -o FSTYPE | tail -n1 || true)
  [[ "$fs" =~ ^(cifs|nfs|nfs4)$ ]]
}

detect_server_ip(){ ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++)if($i=="src"){print $(i+1);exit}}'; }
detect_lan_subnet(){
  local iface
  iface=$(ip -4 route show default | awk 'NR==1{for(i=1;i<=NF;i++)if($i=="dev"){print $(i+1);exit}}')
  ip -o -4 addr show dev "$iface" scope global | awk 'NR==1{print $4}'
}

configure_storage(){
  header 'ALMACENAMIENTO'
  mapfile -t mounts < <(network_mounts)
  if (( ${#mounts[@]} )); then
    printf 'Unidades de red montadas:\n'
    local row target fstype
    for row in "${mounts[@]}"; do IFS=$'\t' read -r target fstype <<< "$row"; printf '  %s (%s)\n' "$target" "$fstype"; done
  else warn 'No hay unidades NFS/SMB montadas. El fallback será local.'; fi
  cat <<'EOF'
  1) Automático: NAS si está disponible ahora; si no, almacenamiento local
  2) Todo local: ~/dockers/<aplicación>/data
  3) Híbrido: datos voluminosos en NAS y datos críticos en local
EOF
  local option mode mount='' n i backend=local nas_root='' backup_root old_backend installed_count
  read -r -p 'Modo [1]: ' option; option=${option:-1}
  case "$option" in 1) mode=auto;; 2) mode=local;; 3) mode=hybrid;; *) die 'Modo no válido.';; esac

  if [[ "$mode" != local ]]; then
    if (( ${#mounts[@]} )); then
      printf 'Montajes disponibles:\n'
      for i in "${!mounts[@]}"; do IFS=$'\t' read -r target fstype <<< "${mounts[$i]}"; printf ' %d) %s (%s)\n' "$((i+1))" "$target" "$fstype"; done
      read -r -p 'Número de montaje [1]: ' n; n=${n:-1}
      (( n>=1 && n<=${#mounts[@]} )) || die 'Selección no válida.'
      IFS=$'\t' read -r mount _ <<< "${mounts[$((n-1))]}"
    elif [[ "$mode" == hybrid ]]; then
      if confirm 'El modo híbrido necesita NAS. ¿Ejecutar el asistente de montaje?' S; then
        run_external_script "$HOMELAB_ROOT/scripts/montar_nas_corregido.sh"
        mapfile -t mounts < <(network_mounts)
        (( ${#mounts[@]} )) || die 'No se detectó un montaje de red.'
        IFS=$'\t' read -r mount _ <<< "${mounts[0]}"
      else die 'No se puede usar modo híbrido sin NAS.'; fi
    fi
  fi

  if [[ -n "$mount" ]] && active_network_mount "$mount"; then
    backend=nas; nas_root="${mount%/}/dockers"; backup_root="$nas_root/backups"
  else
    backup_root="$(config_get '.local_root')/backups"
  fi
  old_backend=$(config_get '.storage.active_backend')
  installed_count=$(jq '.installed|length' "$STATE_FILE")
  if (( installed_count > 0 )) && [[ "$old_backend" =~ ^(local|nas)$ && "$old_backend" != "$backend" ]]; then
    warn 'Las aplicaciones ya instaladas conservarán sus rutas actuales.'
    warn 'El nuevo modo solo se aplicará a aplicaciones que todavía no tengan rutas fijadas.'
    confirm '¿Guardar el nuevo modo para futuras aplicaciones?' N || return 0
  fi

  config_set '.storage.mode=$m | .storage.active_backend=$b | .storage.pinned=true | .storage.nas_mount=$n | .storage.nas_root=$r | .storage.backup_root=$k' \
    --arg m "$mode" --arg b "$backend" --arg n "$mount" --arg r "$nas_root" --arg k "$backup_root"
  config_set '.network.server_ip=$ip | .network.lan_subnet=$lan' --arg ip "$(detect_server_ip)" --arg lan "$(detect_lan_subnet)"
  [[ "$backend" == nas ]] && ensure_nas_sentinel
  ok "Modo guardado para nuevas aplicaciones: $backend. Backups: $backup_root"
}

resolve_active_storage(){
  local mode backend mount local_root
  mode=$(config_get '.storage.mode'); mount=$(config_get '.storage.nas_mount'); local_root=$(config_get '.local_root')
  backend=$(config_get '.storage.active_backend')
  if [[ "$backend" == nas ]]; then
    active_network_mount "$mount" || die 'El NAS configurado no está disponible. No se realizará fallback automático para rutas ya fijadas.'
  elif [[ "$backend" != local ]]; then
    backend=local
    if [[ "$mode" == hybrid ]]; then active_network_mount "$mount" || die 'El modo híbrido necesita NAS.'; backend=nas
    elif [[ "$mode" == auto && -n "$mount" ]] && active_network_mount "$mount"; then backend=nas; fi
    config_set '.storage.active_backend=$b | .storage.pinned=true' --arg b "$backend"
  fi
  if [[ "$backend" == local ]]; then
    [[ -n "$(config_get '.storage.backup_root')" ]] || config_set '.storage.backup_root=$p' --arg p "$local_root/backups"
  else
    [[ -n "$(config_get '.storage.backup_root')" ]] || config_set '.storage.backup_root=$p' --arg p "$(config_get '.storage.nas_root')/backups"
    ensure_nas_sentinel
  fi
  config_set '.network.server_ip=$ip | .network.lan_subnet=$lan' --arg ip "$(detect_server_ip)" --arg lan "$(detect_lan_subnet)"
}

nas_available_now(){
  local mount root
  mount=$(config_get '.storage.nas_mount'); root=$(config_get '.storage.nas_root')
  [[ -n "$mount" && -n "$root" ]] || return 1
  active_network_mount "$mount" || return 1
  timeout 20 stat "$root/.homelab-nas" >/dev/null 2>&1
}

ensure_nas_sentinel(){
  local root
  root=$(config_get '.storage.nas_root'); [[ -n "$root" ]] || die 'NAS_ROOT vacío.'
  mkdir -p "$root" "$(config_get '.storage.backup_root')"
  touch "$root/.homelab-nas" || die "No se puede escribir en $root"
}

safe_managed_path(){
  local path=$1 local_root nas_root resolved parent
  local_root=$(realpath -m "$(config_get '.local_root')")
  nas_root=$(config_get '.storage.nas_root')
  [[ -n "$nas_root" ]] && nas_root=$(realpath -m "$nas_root")
  resolved=$(realpath -m "$path")
  [[ "$resolved" == "$local_root"/* || ( -n "$nas_root" && "$resolved" == "$nas_root"/* ) ]] || die "Ruta fuera de las raíces gestionadas: $path"
  parent=$(dirname "$resolved")
  while [[ "$parent" != / && "$parent" != "$local_root" && "$parent" != "$nas_root" ]]; do
    [[ ! -L "$parent" ]] || die "Se rechaza un directorio simbólico en la ruta gestionada: $parent"
    parent=$(dirname "$parent")
  done
}

apply_storage_permissions(){
  local app=$1 item=$2 path=$3 fallback host_uid host_gid uid gid acl_spec writer_count fs_type
  local -a acl_args=() writers=()
  host_uid=$(id -u "$CALLING_USER"); host_gid=$(id -g "$CALLING_USER")
  fallback=$(jq -r --arg i "$item" '.storage[]|select(.id==$i)|.fallback_mode' "$(manifest "$app")")
  mapfile -t writers < <(jq -r --arg i "$item" '.storage[]|select(.id==$i)|.write_ids[]?|[.uid,.gid]|@tsv' "$(manifest "$app")")
  writer_count=${#writers[@]}

  # Never silently accept a world-writable directory from a module descriptor.
  if (( 8#$fallback & 0002 )); then
    if [[ "$HOMELAB_ALLOW_INSECURE_PERMISSIONS" != 1 ]]; then
      die "$app/$item solicita permisos inseguros ($fallback). Corrige el módulo o usa --allow-insecure-permissions de forma consciente."
    fi
    warn "$app/$item: se permiten permisos inseguros por petición explícita."
  fi

  if (( writer_count == 0 )); then
    chmod "$fallback" "$path" || die "No se pudieron aplicar permisos $fallback en $path"
    return 0
  fi

  acl_args+=("u:${host_uid}:rwx" "g:${host_gid}:rwx" "d:u:${host_uid}:rwx" "d:g:${host_gid}:rwx" "m::rwx" "d:m::rwx")
  for writer in "${writers[@]}"; do
    IFS=$'\t' read -r uid gid <<< "$writer"
    acl_args+=("u:${uid}:rwx" "g:${gid}:rwx" "d:u:${uid}:rwx" "d:g:${gid}:rwx")
  done
  acl_spec=$(IFS=,; printf '%s' "${acl_args[*]}")
  if command -v setfacl >/dev/null 2>&1 && setfacl -m "$acl_spec" "$path" 2>/dev/null; then
    chmod 0770 "$path" 2>/dev/null || true
    return 0
  fi

  # Second choice: assign the directory to the sole container UID/GID. This is
  # appropriate on local filesystems and some NAS exports without root_squash.
  if (( writer_count == 1 )); then
    IFS=$'\t' read -r uid gid <<< "${writers[0]}"
    if as_root chown "$uid:$gid" "$path" 2>/dev/null && as_root chmod 2770 "$path" 2>/dev/null; then
      warn "$app/$item: ACL no disponible; se usó propietario $uid:$gid y modo 2770."
      return 0
    fi
  fi

  fs_type=$(findmnt -rn -T "$path" -o FSTYPE | tail -n1 || true)
  if [[ "$HOMELAB_ALLOW_INSECURE_PERMISSIONS" == 1 ]]; then
    chmod 0777 "$path" || die "No se pudieron preparar permisos en $path"
    warn "$app/$item: último recurso inseguro 0777 aplicado en $fs_type."
    return 0
  fi

  die "$app/$item: el sistema de archivos ${fs_type:-desconocido} no admite las ACL/propiedad necesarias. Ajusta permisos en el NAS o ejecuta con --allow-insecure-permissions bajo tu responsabilidad."
}

computed_storage_path(){
  local app=$1 item=$2 preferred local_rel nas_rel backend local_root nas_root network_allowed
  preferred=$(jq -r --arg i "$item" '.storage[]|select(.id==$i)|.preferred' "$(manifest "$app")")
  local_rel=$(jq -r --arg i "$item" '.storage[]|select(.id==$i)|.local' "$(manifest "$app")")
  nas_rel=$(jq -r --arg i "$item" '.storage[]|select(.id==$i)|.nas' "$(manifest "$app")")
  network_allowed=$(jq -r --arg i "$item" '.storage[]|select(.id==$i)|.network_allowed' "$(manifest "$app")")
  backend=$(config_get '.storage.active_backend'); local_root=$(config_get '.local_root'); nas_root=$(config_get '.storage.nas_root')
  if [[ "$preferred" == nas && "$network_allowed" == true && "$backend" == nas && -n "$nas_rel" ]]; then
    printf '%s/%s' "$nas_root" "$nas_rel"
  else
    printf '%s/%s/data/%s' "$local_root" "$app" "$local_rel"
  fi
}

storage_path(){
  local app=$1 item=$2 saved
  saved=$(config_get ".apps[\"$app\"].storage_paths[\"$item\"]")
  [[ -n "$saved" ]] && { printf '%s' "$saved"; return; }
  computed_storage_path "$app" "$item"
}

prepare_app_storage(){
  local app=$1 item path env uses_nas=false nas_root paths='{}'
  nas_root=$(config_get '.storage.nas_root')
  while IFS=$'\t' read -r item env; do
    path=$(storage_path "$app" "$item")
    safe_managed_path "$path"
    mkdir -p "$path"
    apply_storage_permissions "$app" "$item" "$path"
    export "STORAGE_${env}=$path"
    paths=$(jq -c --arg item "$item" --arg path "$path" '.[$item]=$path' <<< "$paths")
    [[ -n "$nas_root" && "$path" == "$nas_root"/* ]] && uses_nas=true
  done < <(jq -r '.storage[]?|[.id,.env]|@tsv' "$(manifest "$app")")
  config_set ".apps[\"$app\"].storage_paths=\$p | .apps[\"$app\"].uses_nas=\$u" --argjson p "$paths" --argjson u "$uses_nas"
  export HOMELAB_APP_STORAGE_JSON="$paths"
}

storage_paths_json(){
  local app=$1 paths='{}' item path
  while read -r item; do path=$(storage_path "$app" "$item"); paths=$(jq -c --arg i "$item" --arg p "$path" '.[$i]=$p' <<< "$paths"); done < <(jq -r '.storage[]?.id' "$(manifest "$app")")
  printf '%s' "$paths"
}
