# Primera instalación

## 1. Preparar el paquete

```bash
unzip NidoOps-6.0.0.zip
cd NidoOps-6.0.0
chmod +x nidoops
./nidoops validate
```

El lanzador usa el entorno virtual del runtime cuando existe. En una carpeta descargada puede usar Python del sistema si tiene las dependencias; en caso contrario ejecuta `bootstrap.sh`.

## 2. Ejecutar la instalación guiada

```bash
./nidoops guided
```

El asistente guía por:

1. Diagnóstico previo.
2. IP fija.
3. Almacenamiento local o NAS.
4. Aplicaciones.
5. Versiones.
6. Dominios y certificados.
7. Plan.
8. Aplicación del plan.
9. Temporizadores.
10. Diagnóstico final.

## 3. Sin NAS

No es obligatorio tener una unidad de red. Los datos se guardan en:

```text
~/dockers/<aplicacion>/data/
~/dockers/backups/
```

## 4. Con NAS

El modo híbrido coloca datos voluminosos en `NAS/dockers/`, pero mantiene bases de datos y configuración crítica en el SSD local.

## 5. Instalar el runtime permanente

```bash
nidoops self install
```

Se crean:

```text
/opt/homelab-installer/releases/<release>/
/opt/homelab-installer/current
/usr/local/bin/homelab
```

Después de comprobar `nidoops self status` y `nidoops doctor`, la carpeta descargada puede eliminarse.

## 6. Activar Restic (opcional)

Después de configurar repositorio y fichero de contraseña:

```bash
nidoops backup --init
nidoops backup
```

No ejecutes `--init` contra una ruta que ya contenga un repositorio distinto. El instalador registra y comprueba su identidad.
