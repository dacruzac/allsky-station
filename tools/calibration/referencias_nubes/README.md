# Referencias de nubosidad

`calcular_referencias_nubes.py` construye las referencias despejadas que utiliza el método de brillo/canales a partir de imágenes seleccionadas de la cámara propia. `generar_modelo_lunar_angular.py` obtiene el modelo angular asociado a la contribución lunar.

Estas herramientas son posteriores a la calibración geométrica. Sus entradas deben pertenecer a la misma cámara, transformación de imagen y emplazamiento que la estación operativa.

1. Reúna carpetas separadas de cielo despejado sin Luna y con Luna. Los nombres deben contener `YYYYMMDD_HHMMSS` en hora local.
2. Ejecute `calcular_referencias_nubes.py --help` y genere una referencia base en una carpeta nueva.
3. Valide esa referencia y pásela mediante `--base-reference` a `generar_modelo_lunar_angular.py` junto con las mismas carpetas fuente.
4. Revise imágenes aceptadas/rechazadas, manifiestos y diagnósticos antes de copiar `manifest.json`, `brillo/`, `canales_blur31/` y `luna_angular/` a `calibracion/activa/nubes_rb_global_angular/`.

Las herramientas no contienen rutas ni datos predeterminados de una estación: todas las fuentes y salidas se indican explícitamente. Consulte el flujo completo en [`docs/calibration.md`](../../../docs/calibration.md).

No se incluyen referencias de producción de la campaña: no serían transferibles a otra instalación y ocupan un volumen innecesario.
