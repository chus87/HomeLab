#!/usr/bin/env bash

render_duckdns_update_script(){
  local label=$1 token_file=$2 output=$3
  [[ "$label" =~ ^[a-z0-9-]+$ ]] || die 'Etiqueta DuckDNS no válida.'
  [[ "$token_file" == /* ]] || die 'La ruta del token DuckDNS debe ser absoluta.'
  cat > "$output" <<EOF
#!/usr/bin/env bash
set -Eeuo pipefail
token="\$(<$(printf '%q' "$token_file"))"
[[ "\$token" =~ ^[A-Za-z0-9._-]+$ ]]
config="\$(mktemp)"
trap 'rm -f "\$config"' EXIT
chmod 600 "\$config"
{
  printf 'url = "https://www.duckdns.org/update"\nget\n'
  printf 'data-urlencode = "domains=%s"\n' $(printf '%q' "$label")
  printf 'data-urlencode = "token=%s"\n' "\$token"
  printf 'data-urlencode = "ip="\nfail\nsilent\nshow-error\nretry = 3\nconnect-timeout = 10\nmax-time = 30\n'
} > "\$config"
result="\$(curl --config "\$config")"
[[ "\$result" == OK ]]
EOF
  chmod 0750 "$output"
}

install_duckdns_timer(){
  local label=$1 token_file=$2
  render_duckdns_update_script "$label" "$token_file" "$STATE_DIR/duckdns-update.sh"
  as_root install -m 0750 -o root -g root "$STATE_DIR/duckdns-update.sh" /usr/local/sbin/homelab-duckdns-update
  cat <<'EOF' | as_root tee /etc/systemd/system/homelab-duckdns.service >/dev/null
[Unit]
Description=Actualizar la IP pública de DuckDNS
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/homelab-duckdns-update
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadOnlyPaths=/etc/homelab
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
RestrictSUIDSGID=true
LockPersonality=true
RestrictRealtime=true
SystemCallArchitectures=native
UMask=0077
EOF
  cat <<'EOF' | as_root tee /etc/systemd/system/homelab-duckdns.timer >/dev/null
[Unit]
Description=Actualizar DuckDNS cada cinco minutos

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
RandomizedDelaySec=30s
Persistent=true

[Install]
WantedBy=timers.target
EOF
  as_root systemctl daemon-reload
  as_root systemctl enable --now homelab-duckdns.timer >/dev/null
}

install_all_timers(){
  sudo -v; install_runtime_copy
  local runtime user_group backup_time update_day update_time day
  local -a backup_days=()
  runtime=$(runtime_current)
  user_group=$(id -gn "$CALLING_USER")
  mapfile -t backup_days < <(jq -r '.schedules.backup_days[]' "$CONFIG_FILE")
  backup_time=$(config_get '.schedules.backup_time'); update_day=$(config_get '.schedules.system_update_day'); update_time=$(config_get '.schedules.system_update_time')
  [[ "$backup_time" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die 'Hora de backup no válida.'
  [[ "$update_time" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die 'Hora de actualización no válida.'
  (( ${#backup_days[@]} > 0 )) || die 'No hay días de backup.'
  for day in "${backup_days[@]}"; do [[ "$day" =~ ^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)$ ]] || die "Día inválido: $day"; done
  [[ "$update_day" =~ ^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)$ ]] || die "Día inválido: $update_day"

  cat <<EOF | as_root tee /etc/systemd/system/homelab-start.service >/dev/null
[Unit]
Description=Arrancar aplicaciones seleccionadas del homelab
After=network-online.target docker.service remote-fs.target
Wants=network-online.target remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
User=$CALLING_USER
Group=$user_group
SupplementaryGroups=docker
Environment=HOME=$CALLING_HOME
ExecStart=$runtime/homelab.sh --non-interactive start
TimeoutStartSec=0
RemainAfterExit=yes
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
RestrictSUIDSGID=true
LockPersonality=true
RestrictRealtime=true
SystemCallArchitectures=native
UMask=0077

[Install]
WantedBy=multi-user.target
EOF

  cat <<EOF | as_root tee /etc/systemd/system/homelab-backup.service >/dev/null
[Unit]
Description=Backup modular del homelab
After=network-online.target docker.service remote-fs.target
Wants=network-online.target remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
User=$CALLING_USER
Group=$user_group
SupplementaryGroups=docker
Environment=HOME=$CALLING_HOME
ExecStart=$runtime/homelab.sh --non-interactive backup
TimeoutStartSec=0
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
RestrictSUIDSGID=true
LockPersonality=true
RestrictRealtime=true
SystemCallArchitectures=native
EOF
  {
    cat <<'EOF'
[Unit]
Description=Dos backups semanales del homelab

[Timer]
EOF
    for day in "${backup_days[@]}"; do printf 'OnCalendar=%s *-*-* %s:00\n' "$day" "$backup_time"; done
    cat <<'EOF'
AccuracySec=5min
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
EOF
  } | as_root tee /etc/systemd/system/homelab-backup.timer >/dev/null

  cat <<EOF | as_root tee /etc/systemd/system/homelab-nas-watch.service >/dev/null
[Unit]
Description=Vigilar el NAS usado por el homelab
After=docker.service network-online.target remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
User=$CALLING_USER
Group=$user_group
SupplementaryGroups=docker
Environment=HOME=$CALLING_HOME
ExecStart=$runtime/homelab.sh --non-interactive internal nas-watch
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
RestrictSUIDSGID=true
LockPersonality=true
RestrictRealtime=true
SystemCallArchitectures=native
UMask=0077
EOF
  cat <<'EOF' | as_root tee /etc/systemd/system/homelab-nas-watch.timer >/dev/null
[Unit]
Description=Comprobar el NAS del homelab cada minuto

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=10s
Persistent=true

[Install]
WantedBy=timers.target
EOF

  cat <<EOF | as_root tee /etc/systemd/system/homelab-system-update.service >/dev/null
[Unit]
Description=Actualizar Ubuntu y reiniciar si la actualización termina correctamente
After=network-online.target
Wants=network-online.target
Conflicts=homelab-backup.service

[Service]
Type=oneshot
Environment="HOMELAB_MAINTENANCE_LOCK=$MAINTENANCE_LOCK"
ExecStart=$runtime/scripts/system-update.sh
TimeoutStartSec=0
UMask=0077
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
PrivateTmp=true
ProtectHome=true
EOF
  cat <<EOF | as_root tee /etc/systemd/system/homelab-system-update.timer >/dev/null
[Unit]
Description=Actualización semanal nocturna con reinicio

[Timer]
OnCalendar=$update_day *-*-* $update_time:00
AccuracySec=5min
RandomizedDelaySec=10min
Persistent=false

[Install]
WantedBy=timers.target
EOF

  as_root systemctl daemon-reload
  as_root systemctl enable homelab-start.service homelab-backup.timer homelab-system-update.timer >/dev/null
  as_root systemctl enable --now homelab-backup.timer homelab-system-update.timer >/dev/null
  if jq -e '.installed|to_entries[]?|select(.value.uses_nas==true)' "$STATE_FILE" >/dev/null; then
    as_root systemctl enable --now homelab-nas-watch.timer >/dev/null
  else as_root systemctl disable --now homelab-nas-watch.timer 2>/dev/null || true; fi
  ok 'Runtime, servicios y temporizadores instalados.'
}
