# Referencia de comandos

## Opciones globales

```text
--config RUTA
--non-interactive
--yes, -y
--json
--dry-run
--allow-insecure-permissions
--verbose
--version
```

## Instalación y mantenimiento

| Comando | Función |
|---|---|
| `homelab menu` | Menú interactivo. |
| `homelab guided` | Instalación guiada. |
| `homelab plan [--save RUTA]` | Calcula cambios y opcionalmente guarda el plan. |
| `homelab apply [--plan RUTA]` | Aplica un plan nuevo o guardado. |
| `homelab apply --resume [ID]` | Reanuda la última operación fallida o una concreta. |
| `homelab pull` | Descarga imágenes seleccionadas. |
| `homelab start` | Arranca aplicaciones seleccionadas. |
| `homelab stop` | Detiene aplicaciones seleccionadas. |
| `homelab doctor [preflight|full]` | Diagnóstico. |
| `homelab timers` | Instala/repara tareas systemd. |

## Historial de operaciones

```bash
homelab operations list [--limit N] [--command COMANDO]
homelab operations show OPERATION_ID
homelab operations resume [OPERATION_ID]
homelab operations rollback OPERATION_ID
```

Los planes guardados incluyen precondiciones. `apply --plan` se niega a ejecutar cuando han cambiado configuración, lock, catálogo o estado. El rollback histórico solo admite acciones reversibles y exige el backup de seguridad de upgrades/downgrades.

## Catálogo y aplicaciones

```bash
homelab catalog
homelab apps select
homelab apps list
homelab apps enabled
homelab apps enable APP...
homelab apps disable APP...
homelab apps features APP
homelab apps feature APP FEATURE enable
homelab apps feature APP FEATURE disable
```

`features` muestra excepciones de seguridad soportadas y activadas. `feature` modifica la configuración deseada; ejecuta después `homelab plan` y `homelab apply`.

`enable` y `disable` cambian únicamente la selección deseada. Para materializar el cambio en Docker hay que ejecutar después `homelab plan` y `homelab apply`.

## Versiones

```bash
homelab versions list
homelab versions check
homelab versions refresh
homelab versions select
homelab versions set APP recommended
homelab versions set APP latest
homelab versions set APP VERSION
```

## Almacenamiento y dominios

```bash
homelab storage
homelab domains
homelab domains --configure
homelab ip
homelab nas
```

## Backups

```bash
homelab backup [APP]
homelab backup --init        # solo Restic; crea y registra el repositorio
homelab restore APP ORIGEN
homelab restore APP ORIGEN --verify-only
```

## Configuración

```bash
homelab config show
homelab config validate
homelab config set CLAVE VALOR
```

## Desarrollo

```bash
homelab validate [fast|integration|all]
homelab validate-app APP
homelab test-app APP [local|hybrid]
homelab scaffold ID [PLANTILLA]
homelab docs
```

## Runtime

```bash
homelab self install
homelab self update
homelab self status
homelab self verify
homelab self rollback
homelab self prune --keep 3
```

## Códigos principales

```text
0 correcto
1 error operativo
2 diagnóstico con avisos
3 configuración inválida
4 dependencia ausente
5 conflicto
6 cancelado
7 rollback completado
8 rollback fallido
```
