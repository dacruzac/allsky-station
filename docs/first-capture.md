# Primera captura

## Comprobar la cámara

Antes de iniciar el servicio, obtenga una imagen independiente:

```bash
rpicam-still --timeout 1000 --output /tmp/allsky_test.jpg
```

Revise enfoque, círculo fisheye, reflejos, orientación, condensación y zonas ocultas. Esta prueba no usa el software científico.

## Ejecutar la adquisición en primer plano

```bash
cd /ruta/real/Estacion_AllSky
set -a; . configuracion/estacion-allsky.env; set +a
.venv/bin/python estacion_allsky.py
```

El proceso espera el siguiente límite de cadencia antes de capturar. Espere al menos una iteración y detenga con `Ctrl+C`. Compruebe que se han creado el directorio mensual, el ciclo observacional, una imagen y el CSV correspondiente. Los sensores desactivados o no válidos deben producir campos nulos/equivalentes sin impedir las demás operaciones.

La primera prueba debe hacerse con backup y tareas diferidas desactivados. Cuando el funcionamiento en primer plano sea estable, active el servicio systemd.
