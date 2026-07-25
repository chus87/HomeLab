from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

from ..errors import DockerError, MissingDependencyError
from ..runner import CommandRunner


def _normalized_repository(reference: str) -> str:
    value = reference.strip().split("@", 1)[0]
    slash = value.rfind("/")
    colon = value.rfind(":")
    if colon > slash:
        value = value[:colon]
    if value.startswith("docker.io/"):
        value = value[len("docker.io/") :]
    if "/" not in value:
        value = f"library/{value}"
    return value.lower()


class DockerService:
    def __init__(self, runner: CommandRunner, logger=None) -> None:
        self.runner = runner
        self.logger = logger

    def command(self) -> list[str]:
        if shutil.which("docker") is None:
            raise MissingDependencyError("Docker no está instalado")
        result = self.runner.run(["docker", "info"], check=False)
        return ["docker"] if result.returncode == 0 else ["sudo", "docker"]

    def run(self, args: list[str], **kwargs):
        return self.runner.run(self.command() + args, **kwargs)

    def info_ok(self) -> bool:
        try:
            return self.run(["info"], check=False).returncode == 0
        except MissingDependencyError:
            return False

    def compose_files(self, app_dir: Path, *, locked: bool = True) -> list[str]:
        files = ["-f", "compose.yaml"]
        if (app_dir / "compose.features.yaml").is_file():
            files += ["-f", "compose.features.yaml"]
        if locked and (app_dir / "compose.lock.yaml").is_file():
            files += ["-f", "compose.lock.yaml"]
        return files

    def compose(self, app_dir: Path, args: list[str], **kwargs):
        return self.run(["compose", *self.compose_files(app_dir), *args], cwd=app_dir, **kwargs)

    def compose_unlocked(self, app_dir: Path, args: list[str], **kwargs):
        return self.run(["compose", *self.compose_files(app_dir, locked=False), *args], cwd=app_dir, **kwargs)

    def project_running(self, app_dir: Path) -> bool:
        result = self.compose(app_dir, ["ps", "--status", "running", "-q"], check=False)
        return bool(result.stdout.strip())

    def ensure_network(self, name: str, subnet: str) -> None:
        inspect = self.run(["network", "inspect", name], check=False)
        if inspect.returncode == 0:
            data = json.loads(inspect.stdout)
            actual = ""
            try:
                actual = data[0]["IPAM"]["Config"][0]["Subnet"]
            except (IndexError, KeyError, TypeError):
                pass
            if actual and actual != subnet:
                raise DockerError(f"La red {name} usa {actual}, se esperaba {subnet}")
            return
        self.run(["network", "create", "--driver", "bridge", "--subnet", subnet, name])

    def pull_references(self, references: list[str]) -> None:
        for reference in references:
            self.run(["pull", reference], timeout=1800)

    def image_record(self, reference: str) -> dict[str, str]:
        result = self.run(["image", "inspect", reference, "--format", "{{json .RepoDigests}}|{{.Id}}"], check=False)
        if result.returncode != 0:
            return {"reference": reference, "resolved": reference, "image_id": ""}
        digests_raw, _, image_id = result.stdout.strip().partition("|")
        try:
            digests = json.loads(digests_raw)
        except json.JSONDecodeError:
            digests = []
        if not isinstance(digests, list):
            digests = []
        requested_repository = _normalized_repository(reference)
        matching = [
            str(item)
            for item in digests
            if isinstance(item, str) and _normalized_repository(item) == requested_repository
        ]
        resolved = matching[0] if matching else reference
        return {"reference": reference, "resolved": resolved, "image_id": image_id}

    def write_image_lock(self, app_dir: Path) -> list[dict[str, str]]:
        config = self.compose_unlocked(app_dir, ["config", "--format", "json"], timeout=120)
        data = json.loads(config.stdout)
        records: list[dict[str, str]] = []
        services: dict[str, Any] = {}
        for service, item in data.get("services", {}).items():
            reference = item.get("image")
            if not reference:
                continue
            record = self.image_record(str(reference))
            record["service"] = service
            records.append(record)
            services[service] = {"image": record["resolved"]}
        lock_path = app_dir / "compose.lock.yaml"
        if yaml is not None:
            lock_path.write_text(yaml.safe_dump({"services": services}, sort_keys=True), encoding="utf-8")
        else:
            lines = ["services:"]
            for service, item in sorted(services.items()):
                lines += [f"  {service}:", f"    image: {item['image']}"]
            lock_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        lock_path.chmod(0o644)
        return records

    def container_states(self, app_dir: Path) -> list[dict[str, str]]:
        ids = self.compose(app_dir, ["ps", "-q"], check=False).stdout.split()
        states: list[dict[str, str]] = []
        for container_id in ids:
            result = self.run(
                ["inspect", "-f", "{{.Name}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}", container_id],
                check=False,
            )
            if result.returncode == 0:
                name, status, health = (result.stdout.strip().split("|", 2) + ["", ""])[:3]
                states.append({"id": container_id, "name": name.lstrip("/"), "status": status, "health": health})
        return states
