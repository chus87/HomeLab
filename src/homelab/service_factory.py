from __future__ import annotations

from dataclasses import dataclass

from .catalog import Catalog
from .context import AppContext
from .db import StateStore
from .models import HomelabSettings
from .logging import LoggerPort
from .models.configuration import settings_to_json
from .operations.backup import BackupManager
from .operations.health import HealthChecker
from .operations.hooks import HookExecutor
from .operations.restore import RestoreManager
from .ports import ApplyBackup, ApplyHealth, ApplyHooks, ApplyStorage, ContainerRuntime, OperationRepository
from .runner import CommandRunner
from .storage import StorageManager


@dataclass(frozen=True, slots=True)
class RuntimeServices:
    storage: StorageManager
    hooks: HookExecutor
    health: HealthChecker
    backup: BackupManager
    restore: RestoreManager


def build_apply_services(
    context: AppContext,
    settings: HomelabSettings,
    catalog: Catalog,
    state: OperationRepository,
    runner: CommandRunner,
    docker: ContainerRuntime,
    logger: LoggerPort | None = None,
) -> tuple[ApplyStorage, ApplyHooks, ApplyHealth, ApplyBackup]:
    """Construye los servicios de aplicación desde una instantánea inmutable.

    Cada adaptador recibe su propia serialización JSON. No se comparte ningún
    diccionario mutable y no es necesario copiar recursivamente estructuras ya
    representadas por ``HomelabSettings``.
    """

    storage = StorageManager(context, settings_to_json(settings), runner, logger)
    hooks = HookExecutor(context, settings_to_json(settings), catalog, runner, logger)
    health = HealthChecker(catalog, docker, hooks, state, settings_to_json(settings))
    backup = BackupManager(
        context,
        settings_to_json(settings),
        catalog,
        state,
        hooks,
        docker,
        runner,
        storage,
        logger,
    )
    return storage, hooks, health, backup


def build_runtime_services(
    context: AppContext,
    settings: HomelabSettings,
    catalog: Catalog,
    state: StateStore,
    runner: CommandRunner,
    docker: ContainerRuntime,
    logger: LoggerPort | None = None,
) -> RuntimeServices:
    storage, hooks, health, backup = build_apply_services(
        context,
        settings,
        catalog,
        state,
        runner,
        docker,
        logger,
    )
    assert isinstance(storage, StorageManager)
    assert isinstance(hooks, HookExecutor)
    assert isinstance(health, HealthChecker)
    assert isinstance(backup, BackupManager)
    restore = RestoreManager(
        context,
        settings_to_json(settings),
        catalog,
        state,
        backup,
        hooks,
        health,
        docker,
        storage,
        logger,
    )
    return RuntimeServices(storage, hooks, health, backup, restore)
