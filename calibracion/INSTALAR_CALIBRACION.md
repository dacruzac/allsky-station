# Activación de la calibración propia

Esta carpeta se distribuye sin una solución activa. La geometría y los modelos de referencia dependen de la cámara, el objetivo, su orientación y el emplazamiento.

Después de completar y verificar el procedimiento de [calibración geométrica](../docs/calibration.md), copie en `calibracion/activa/geometria/`:

- `calibration.json`
- `pixel_geometry.py`

Para el detector R/B global con modelo lunar angular copie además su conjunto validado en `calibracion/activa/nubes_rb_global_angular/`:

- `manifest.json`
- `brillo/`
- `canales_blur31/`
- `luna_angular/`

Los diagnósticos y medidas de ajuste deben conservarse fuera de la carpeta activa como trazabilidad, pero no son necesarios en la Raspberry para generar productos. No active cobertura nubosa ni brillo instrumental relativo hasta haber validado la solución de la instalación propia.
