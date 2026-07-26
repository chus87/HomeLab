from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml

from ..errors import DockerError, MissingDependencyError
from ..models.docker import DockerContainerState, DockerImageRecord
from ..runner import CommandResult, CommandRunner
from ..types import JsonObject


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

    def run(self, args: list[str], **kwargs: object) -> CommandResult:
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

    def compose(self, app_dir: Path, args: list[str], **kwargs: object) -> CommandResult:
        return self.run(["compose", *self.compose_files(app_dir), *args], cwd=app_dir, **kwargs)

    def compose_unlocked(self, app_dir: Path, args: list[str], **kwargs: object) -> CommandResult:
        return self.run(["compose", *self.compose_files(app_dir, locked=False), *args], cwd=app_dir, **kwargs)

    def project_running(self, app_dir: Path) -> bool:
        result = self.compose(app_dir, ["ps", "--status", "running", "-q"], check=False)
        return bool(result.stdout.strip())

    def ensure_network(self, name: str, subnet: str) -> None:
        inspect = self.run(["network", "inspect", name], check=False)
        if inspect.returncode == 0:
            try:
                data = json.loads(inspect.stdout)
            except json.JSONDecodeError as exc:
                raise DockerError(f"Docker devolvió una inspección inválida para la red {name}") from exc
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

    def image_record_model(self, reference: str) -> DockerImageRecord:
        result = self.run(["image", "inspect", reference, "--format", "{{json .RepoDigests}}|{{.Id}}"], check=False)
        if result.returncode != 0:
            return DockerImageRecord(reference=reference, resolved=reference, image_id="")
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
        return DockerImageRecord(reference=reference, resolved=resolved, image_id=image_id)

    def image_record(self, reference: str) -> dict[str, str]:
        """Adaptador compatible para consumidores que esperan un diccionario."""
        return self.image_record_model(reference).to_mapping()

    def write_image_lock(self, app_dir: Path) -> list[dict[str, str]]:
        config = self.compose_unlocked(app_dir, ["config", "--format", "json"], timeout=120)
        try:
            data = json.loads(config.stdout)
        except json.JSONDecodeError as exc:
            raise DockerError("Docker Compose devolvió una configuración JSON inválida") from exc
        raw_services = data.get("services") if isinstance(data, dict) else None
        if not isinstance(raw_services, dict):
            raise DockerError("Docker Compose no devolvió un objeto services válido")
        records: list[dict[str, str]] = []
        services: JsonObject = {}
        for service, item in raw_services.items():
            if not isinstance(item, dict):
                raise DockerError(f"Servicio Compose inválido: {service}")
            reference = item.get("image")
            if not reference:
                continue
            record = self.image_record_model(str(reference))
            service_record = DockerImageRecord(
                reference=record.reference,
                resolved=record.resolved,
                image_id=record.image_id,
                service=str(service),
            )
            records.append(service_record.to_mapping())
            services[str(service)] = {"image": service_record.resolved}
        lock_path = app_dir / "compose.lock.yaml"
        lock_path.write_text(yaml.safe_dump({"services": services}, sort_keys=True), encoding="utf-8")
        lock_path.chmod(0o644)
        return records

    def container_state_models(self, app_dir: Path) -> tuple[DockerContainerState, ...]:
        ids = self.compose(app_dir, ["ps", "-q"], check=False).stdout.split()
        states: list[DockerContainerState] = []
        for container_id in ids:
            result = self.run(
                ["inspect", "-f", "{{.Name}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}", container_id],
                check=False,
            )
            if result.returncode == 0:
                parts = result.stdout.strip().split("|", 2)
                if len(parts) != 3 or not parts[0] or not parts[1]:
                    raise DockerError(f"Docker devolvió un estado inválido para {container_id}")
                name, status, health = parts
                states.append(DockerContainerState(container_id, name.lstrip("/"), status, health))
        return tuple(states)

    def container_states(self, app_dir: Path) -> list[dict[str, str]]:
        """Adaptador compatible para presentadores y plugins antiguos."""
        return [state.to_mapping() for state in self.container_state_models(app_dir)]
