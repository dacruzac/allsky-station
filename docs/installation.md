# Instalación en Raspberry Pi

## 1. Preparar el sistema

Instale Raspberry Pi OS de 64 bits actualizado. Configure zona horaria y sincronización de reloj; habilite cámara e I²C solo cuando correspondan. Compruebe espacio libre y alimentación estable.

```bash
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y git python3-venv python3-pip rpicam-apps ffmpeg i2c-tools fonts-dejavu-core
```

`rclone` solo es necesario para copia externa. La calibración geométrica abre ventanas gráficas y suele ser más cómoda en un PC, usando exactamente las imágenes y transformaciones de la Raspberry.

## 2. Descargar e instalar Python

```bash
git clone https://github.com/dacruzac/allsky-station.git Estacion_AllSky
cd Estacion_AllSky
chmod +x install.sh
./install.sh
```

Añada únicamente los sensores presentes:

```bash
./install.sh --with-bme280 --with-tsl2591 --with-wind
```

Use `--with-calibration` en el equipo de calibración y `--dev` para instalar los tests. Es seguro repetir el script: conserva el perfil local existente. No modifica `/etc`, no instala el crontab y no inicia servicios.

## 3. Configurar el hardware opcional

- Cámara: verifique primero `rpicam-still --list-cameras` y una captura manual.
- I²C: habilítelo con `sudo raspi-config`, reinicie y revise `i2cdetect -y 1`.
- BME280/TSL2591: confirme tensión, dirección y librería antes de activar cada interruptor.
- Anemómetro: compruebe el contacto seco, GPIO, pulsos por vuelta y factor de conversión de su unidad.

Las conexiones de referencia están en [hardware.md](hardware.md) y [ANEMOMETRO_WH-SP-WS01.md](ANEMOMETRO_WH-SP-WS01.md).

## 4. Crear el perfil local

`install.sh` copia la plantilla a `configuracion/estacion-allsky.env` con permisos restrictivos. Sustituya todas las rutas ficticias, coordenadas, zona horaria, nombre y parámetros de su hardware. Mantenga este archivo fuera de Git. Continúe en [configuration.md](configuration.md).

## 5. Validar y obtener la primera captura

```bash
set -a; . configuracion/estacion-allsky.env; set +a
.venv/bin/python scripts/validate_installation.py --skip-hardware
.venv/bin/python scripts/validate_installation.py
```

La primera validación comprueba el perfil; la segunda exige los binarios de hardware activos. Después siga [first-capture.md](first-capture.md). No instale automatización hasta haber comprobado varias capturas en primer plano.

## 6. Calibrar y automatizar

Fije/enfoque la cámara, genere su geometría, máscara y referencias siguiendo [calibration.md](calibration.md). Active cada módulo de forma progresiva. Finalmente genere las unidades de sistema y tareas según [system-services.md](system-services.md).
