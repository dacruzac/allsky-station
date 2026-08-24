# Configuración

El único perfil de estación es `configuracion/estacion-allsky.env`; la plantilla versionada es [estacion-allsky.env.example](../configuracion/estacion-allsky.env.example). Adapte el perfil, nunca los valores internos de `app/config.py`.

## Datos obligatorios

Sustituya `/ruta/absoluta/...` por rutas existentes y escribibles, defina un nombre genérico de estación, zona horaria IANA, latitud/longitud en grados decimales y elevación en metros. `0.0`, `UTC` y las rutas de la plantilla son valores ficticios, no una estación operativa. La cadencia debe ser un entero positivo que divida 1440 minutos.

Proteja el perfil:

```bash
chmod 600 configuracion/estacion-allsky.env
```

## Cámara e imagen

Empiece con máscara y procesado geométrico desactivados. Compruebe resolución, exposición, ganancia, balance de blancos, orientación y círculo fisheye con su sensor. Un `SENSOR_MODE` vacío deja elegir a `rpicam`; solo fije uno después de verificar que no recorta el campo. Mida `SCIENCE_IMAGE_SIZE_PX` sobre la imagen cuadrada ya centrada/recortada y defina `SCIENCE_MIN_ALTITUDE_DEG` según su horizonte útil. Los centros/radios normalizados `0.5` de la plantilla son neutros y deben medirse, no asumirse.

## Activación progresiva

1. Mantenga desactivados backup, sensores, vídeo, detectores y productos calibrados.
2. Valide el perfil y haga capturas locales con la cámara.
3. Active un sensor cada vez y compruebe su columna en el CSV.
4. Enfoque, determine círculo/máscara y calibre la geometría.
5. Prepare referencias despejadas/modelo lunar propios y active nubosidad.
6. Active brillo, frecuencia de nubosidad y trayectorias angulares tras verificar las máscaras resultantes.
7. Active vídeo y detectores tras medir almacenamiento, carga y tiempo libre entre fotografías.
8. Configure `rclone` y Grafana al final; nunca pegue credenciales en la plantilla versionada.

Los interruptores principales son `ESTACION_ALLSKY_ENABLE_ACQUISITION`, `ESTACION_ALLSKY_ENABLE_LOCAL_PRODUCTS` y `ESTACION_ALLSKY_ENABLE_GDRIVE_BACKUP`. Cada sensor/producto tiene además su propio interruptor documentado en la plantilla.

## Validación

```bash
set -a; . configuracion/estacion-allsky.env; set +a
.venv/bin/python scripts/validate_installation.py --skip-hardware
```

Retire `--skip-hardware` en la Raspberry. El validador rechaza placeholders, zonas/coordendas inválidas, rutas incoherentes y módulos calibrados sin sus archivos. Una validación satisfactoria no sustituye la inspección de imágenes, CSV, productos y logs.
