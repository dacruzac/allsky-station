# Estación autónoma de monitorización All-Sky con Raspberry Pi

Software libre para construir una estación autónoma con Raspberry Pi, cámara fisheye y sensores opcionales. Adquiere fotografías y vídeo, registra variables ambientales y genera de forma diferida mapas de nubosidad y brillo instrumental relativo, timelapses, informes y candidatos de trazas u objetos móviles.

La versión `1.0.0` contiene el código ejecutado en la Raspberry Pi, controladores de sensores, procesado científico, herramientas externas de calibración y enfoque, plantillas de `systemd`/`cron`/`logrotate`, integración opcional con Grafana y copia mediante `rclone`, scripts de instalación/mantenimiento y tests.

<p align="center">
  <img src="docs/assets/readme/station-hardware.jpg" alt="Montaje exterior de una estación All-Sky con caja estanca, cúpula y anemómetro" width="100%">
</p>
<p align="center"><sub>Montaje exterior de referencia: caja estanca, cúpula óptica y sensores meteorológicos opcionales.</sub></p>

> No existe una calibración universal. La geometría, el círculo/máscara fisheye, la región científica, los parámetros de cámara y vídeo, las referencias de cielo despejado y los modelos de nubosidad/brillo deben medirse y validarse para cada cámara, objetivo, orientación y emplazamiento. El repositorio no distribuye conjuntos de datos, configuraciones ni calibraciones de la estación usada durante el desarrollo; las imágenes de esta página son ejemplos visuales sin metadatos.

## Capacidades

- Captura fotográfica periódica con `rpicam-still` y adquisición de vídeo configurable con `rpicam-vid`.
- BME280 externo/interno, TSL2591, temperatura de CPU y anemómetro GPIO, todos opcionales y aislados ante fallos.
- Cobertura y frecuencia espacial de nubosidad, brillo instrumental relativo, gráficas, resúmenes, PDF y timelapses.
- Detección diferida de trazas en fotografías y de objetos rápidos/lentos en vídeo.
- Calibración geométrica celeste, ajuste de máscara fisheye y generación de referencias despejadas/modelo lunar.
- Copia externa verificable, retención local segura y publicación opcional de métricas/imágenes para Grafana.

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/assets/readme/allsky-night.jpg" alt="Captura nocturna de cielo completo obtenida con una cámara fisheye" width="100%"><br>
      <sub><strong>Captura nocturna.</strong> La imagen fisheye es el dato de entrada para los módulos científicos.</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/assets/readme/cloud-frequency.webp" alt="Mapa polar de frecuencia espacial de nubosidad nocturna" width="100%"><br>
      <sub><strong>Producto científico.</strong> Frecuencia espacial de nubosidad sobre la región analizada.</sub>
    </td>
  </tr>
</table>

## Hardware general

El núcleo requiere una Raspberry Pi con Raspberry Pi OS de 64 bits, cámara compatible con `rpicam-apps`, objetivo fisheye, almacenamiento, fuente estable y envolvente exterior adecuada. Sensores y red son opcionales. Consulte la [lista de materiales y conexiones](docs/hardware.md) antes de cablear nada.

## Arquitectura

La adquisición controla cámara y sensores y escribe originales/CSV localmente. Los trabajos diferidos consumen esos archivos sin controlar la cámara. La copia externa y Grafana están desacoplados: una pérdida de red no debe detener la observación. Véanse [arquitectura](docs/architecture.md) y [organización de datos](docs/data-layout.md).

## Instalación rápida

```bash
sudo apt update
sudo apt install -y git python3-venv python3-pip rpicam-apps ffmpeg i2c-tools fonts-dejavu-core
git clone https://github.com/dacruzac/allsky-station.git Estacion_AllSky
cd Estacion_AllSky
chmod +x install.sh
./install.sh --dev
```

Edite `configuracion/estacion-allsky.env`, sustituya los placeholders por valores propios y valide antes de iniciar la adquisición:

```bash
set -a; . configuracion/estacion-allsky.env; set +a
.venv/bin/python scripts/validate_installation.py --skip-hardware
rpicam-still --timeout 1000 --output /tmp/allsky_test.jpg
.venv/bin/python estacion_allsky.py
```

El último comando ejecuta el bucle continuo en primer plano; deténgalo con `Ctrl+C` tras comprobar imagen, CSV y log. La guía completa está en [instalación](docs/installation.md), [configuración](docs/configuration.md) y [primera captura](docs/first-capture.md).

## Calibración y productos

Realice primero el enfoque y ajuste del círculo fisheye. Después calibre su propia geometría celeste en un equipo con interfaz gráfica, valide rejillas/residuos y active `calibration.json` y `pixel_geometry.py`. Defina la máscara/región científica y genere con imágenes propias las referencias despejadas y el modelo lunar antes de habilitar nubosidad, brillo o trayectorias angulares. Siga [calibración desde cero](docs/calibration.md) y [productos científicos](docs/scientific-products.md).

<p align="center">
  <img src="docs/assets/readme/moving-object-detection.webp" alt="Seguimiento de un objeto móvil en tres fotogramas consecutivos y sus ampliaciones" width="100%">
</p>
<p align="center"><sub>Ejemplo de seguimiento temporal de un objeto móvil detectado en vídeo.</sub></p>

## Módulos opcionales y automatización

Sensores, vídeo, detectores, copia externa, Grafana y vídeo programado se activan por separado. Consulte [módulos opcionales](docs/optional-modules.md), [servicios y cron](docs/system-services.md), [Grafana](grafana_cloud/README.md) y [operación/mantenimiento](docs/operation.md).

<p align="center">
  <img src="docs/assets/readme/grafana-dashboard.webp" alt="Panel Grafana con estado de adquisición, imagen All-Sky y series meteorológicas" width="100%">
</p>
<p align="center"><sub>Panel remoto opcional con estado de adquisición, última imagen y series ambientales.</sub></p>

## Tests y auditoría pública

```bash
./install.sh --dev
.venv/bin/python -m pytest -q
.venv/bin/python scripts/check_publication.py
```

El segundo comando revisa secretos, rutas/datos locales, calibraciones, observaciones y archivos pesados. La lista manual previa a una Release está en [security-publication-checklist.md](docs/security-publication-checklist.md).

## Documentación y licencia

El índice guiado está en [docs/README.md](docs/README.md). El software se distribuye bajo [GNU GPL v3.0](LICENSE). La autoría y la cita académica se documentan en [AUTHORS.md](AUTHORS.md) y [CITATION.cff](CITATION.cff).
