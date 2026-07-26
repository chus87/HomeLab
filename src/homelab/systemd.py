from __future__ import annotations

import grp
import os
import pwd
import tempfile
from pathlib import Path

from .context import AppContext
from .runner import CommandRunner
from .types import JsonObject


def _systemd_quote(value: str | Path) -> str:
    """Cita un argumento literal y evita expansión accidental de especificadores %."""
    raw = str(value)
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise ValueError("Valor no válido para una unidad systemd")
    escaped = raw.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def _systemd_environment(name: str, value: str | Path) -> str:
    return f"Environment={_systemd_quote(f'{name}={value}')}"


class SystemdInstaller:
    def __init__(self, context: AppContext, config: JsonObject, runner: CommandRunner) -> None:
        self.context = context
        self.config = config
        self.runner = runner

    def _install(self, name: str, content: str, mode: str = "0644") -> None:
        fd, temp_name = tempfile.mkstemp(prefix=name + "-", dir=self.context.paths.state_dir)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
            os.chmod(temp, int(mode, 8))
            self.runner.run(["sudo", "install", "-m", mode, "-o", "root", "-g", "root", str(temp), f"/etc/systemd/system/{name}"])
        finally:
            temp.unlink(missing_ok=True)


    def install_duckdns(self) -> None:
        base = str(self.config["duckdns"].get("base_domain", ""))
        if not self.config["duckdns"].get("enabled") or not base:
            return
        command = "/usr/local/bin/homelab"
        self._install(
            "homelab-duckdns.service",
            f"""[Unit]
Description=Actualizar la IP pública de DuckDNS
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
{_systemd_environment("HOME", self.context.paths.home)}
ExecStart={_systemd_quote(command)} --config {_systemd_quote(self.context.paths.config_file)} --non-interactive internal duckdns-update
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadOnlyPaths=/etc/homelab
UMask=0077
""",
        )
        self._install(
            "homelab-duckdns.timer",
            """[Unit]
Description=Actualizar DuckDNS cada cinco minutos

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
RandomizedDelaySec=30s
Persistent=true

[Install]
WantedBy=timers.target
""",
        )
        self.runner.run(["sudo", "systemctl", "daemon-reload"])
        self.runner.run(["sudo", "systemctl", "enable", "--now", "homelab-duckdns.timer"])

    def install_all(self) -> None:
        user = self.context.paths.user
        account = pwd.getpwnam(user)
        group = grp.getgrgid(account.pw_gid).gr_name
        home = self.context.paths.home
        command = "/usr/local/bin/homelab"
        config_arg = f"--config {_systemd_quote(self.context.paths.config_file)}"
        common = f"User={user}\nGroup={group}\nSupplementaryGroups=docker\n{_systemd_environment('HOME', home)}\n"
        hardening = (
            "NoNewPrivileges=true\nPrivateTmp=true\nProtectSystem=full\n"
            "ProtectKernelTunables=true\nProtectKernelModules=true\nProtectControlGroups=true\n"
            "ProtectKernelLogs=true\nRestrictSUIDSGID=true\nLockPersonality=true\n"
            "RestrictRealtime=true\nSystemCallArchitectures=native\nUMask=0077\n"
        )
        self._install(
            "homelab-start.service",
            f"""[Unit]
Description=Arrancar aplicaciones seleccionadas del homelab
After=network-online.target docker.service remote-fs.target
Wants=network-online.target remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
{common}ExecStart={_systemd_quote(command)} {config_arg} --non-interactive start
TimeoutStartSec=0
RemainAfterExit=yes
{hardening}
[Install]
WantedBy=multi-user.target
""",
        )
        self._install(
            "homelab-backup.service",
            f"""[Unit]
Description=Backup modular del homelab
After=network-online.target docker.service remote-fs.target
Wants=network-online.target remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
{common}ExecStart={_systemd_quote(command)} {config_arg} --non-interactive backup
TimeoutStartSec=0
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
{hardening}
""",
        )
        calendar = "\n".join(f"OnCalendar={day} *-*-* {self.config['schedules']['backup_time']}:00" for day in self.config["schedules"]["backup_days"])
        self._install(
            "homelab-backup.timer",
            f"""[Unit]
Description=Backups programados del homelab

[Timer]
{calendar}
AccuracySec=5min
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
""",
        )
        self._install(
            "homelab-nas-watch.service",
            f"""[Unit]
Description=Vigilar el NAS usado por el homelab
After=docker.service network-online.target remote-fs.target
Requires=docker.service

[Service]
Type=oneshot
{common}ExecStart={_systemd_quote(command)} {config_arg} --non-interactive internal nas-watch
{hardening}
""",
        )
        self._install(
            "homelab-nas-watch.timer",
            """[Unit]
Description=Comprobar el NAS del homelab cada minuto

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=10s
Persistent=true

[Install]
WantedBy=timers.target
""",
        )
        update_day = self.config["schedules"]["system_update_day"]
        update_time = self.config["schedules"]["system_update_time"]
        update_marker = Path("/var/lib/homelab/system-update-pending")
        update_environment = "\n".join(
            (
                _systemd_environment("HOMELAB_MAINTENANCE_LOCK", self.context.paths.locks_dir / "maintenance.lock"),
                _systemd_environment("HOMELAB_COMMAND", command),
                _systemd_environment("HOMELAB_CONFIG", self.context.paths.config_file),
                _systemd_environment("HOMELAB_USER", user),
                _systemd_environment("HOMELAB_HOME", home),
                _systemd_environment("HOMELAB_UPDATE_PENDING_MARKER", update_marker),
            )
        )
        self._install(
            "homelab-system-update.service",
            f"""[Unit]
Description=Actualizar Ubuntu con backup y reinicio condicional
After=network-online.target docker.service remote-fs.target
Wants=network-online.target docker.service remote-fs.target
Conflicts=homelab-backup.service

[Service]
Type=oneshot
{update_environment}
ExecStart=/opt/homelab-installer/current/system/system-update.sh
TimeoutStartSec=0
UMask=0077
Nice=10
IOSchedulingClass=best-effort
IOSchedulingPriority=7
PrivateTmp=true
""",
        )
        self._install(
            "homelab-post-update-check.service",
            f"""[Unit]
Description=Comprobar el homelab después de una actualización con reinicio
After=network-online.target docker.service remote-fs.target
Wants=network-online.target docker.service remote-fs.target
ConditionPathExists={update_marker}

[Service]
Type=oneshot
{update_environment}
ExecStart=/opt/homelab-installer/current/system/post-update-check.sh
TimeoutStartSec=30min
UMask=0077
PrivateTmp=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
""",
        )
        self._install(
            "homelab-system-update.timer",
            f"""[Unit]
Description=Actualización semanal nocturna con reinicio solo cuando sea necesario

[Timer]
OnCalendar={update_day} *-*-* {update_time}:00
AccuracySec=5min
RandomizedDelaySec=10min
Persistent=false

[Install]
WantedBy=timers.target
""",
        )
        self.runner.run(["sudo", "systemctl", "daemon-reload"])
        self.runner.run([
            "sudo", "systemctl", "enable", "homelab-start.service",
            "homelab-post-update-check.service", "homelab-backup.timer", "homelab-system-update.timer",
        ])
        self.runner.run(["sudo", "systemctl", "enable", "--now", "homelab-backup.timer", "homelab-system-update.timer"])
        self.install_duckdns()
        if self.config["storage"].get("active_backend") == "nas":
            self.runner.run(["sudo", "systemctl", "enable", "--now", "homelab-nas-watch.timer"])
        else:
            self.runner.run(["sudo", "systemctl", "disable", "--now", "homelab-nas-watch.timer"], check=False)
