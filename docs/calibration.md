# Calibración de una estación nueva

La geometría y las referencias dependen de cámara, objetivo, enfoque, orientación, recorte y emplazamiento. Repita este proceso después de cualquier cambio físico o de transformación de imagen. El repositorio no incluye una solución real reutilizable.

## 1. Fijar, enfocar y capturar

Monte definitivamente cámara/objetivo y enfoque al infinito. La utilidad de [enfoque](../mantenimiento/enfoque_camara/README.md) ofrece una vista local; no debe exponerse a Internet. Obtenga imágenes con el mismo tamaño, giro, centrado y recorte que usará producción, con reloj correcto y nombres `YYYYMMDD_HHMMSS` en hora local.

## 2. Medir el círculo fisheye y la máscara

```bash
set -a; . configuracion/estacion-allsky.env; set +a
.venv/bin/python tools/calibration/geometria/herramientas/calibrate_fisheye_mask.py RUTA/IMAGEN.jpg
```

Copie centro/radio medidos al perfil, vuelva a capturar y compruebe el borde. La región científica no tiene por qué incluir todo el círculo: excluya carcasa, horizonte obstruido, reflejos permanentes y zonas sin validez científica. Con la geometría final, el sistema usa por defecto la región sobre la altura mínima configurada; valide visualmente que esa región coincide con su máscara y horizonte útil.

## 3. Definir el emplazamiento

Copie `tools/calibration/geometria/station.example.json` a una ubicación de trabajo y sustituya latitud, longitud, elevación y zona IANA. No versione ese archivo si identifica el lugar. La precisión temporal es esencial: un error de reloj se convierte en error angular.

## 4. Reunir referencias celestes

Sin mover la cámara, reúna imágenes de una o más noches despejadas con estrellas bien distribuidas en azimut/altura. Evite saturación, nubes densas e identificaciones dudosas. Sol, Luna o planetas solo deben marcarse cuando su centro sea inequívoco; las estrellas son la referencia nocturna principal.

## 5. Ajustar la geometría

En un equipo con escritorio:

```bash
./install.sh --with-calibration
.venv/bin/python tools/calibration/geometria/calibrate_geometry.py \
  --station-config RUTA/mi_estacion.json
```

Seleccione imágenes y una carpeta vacía de resultados. Marque objetos identificados con seguridad y conserve como `GOOD` solo puntos claros. El mínimo técnico es 12 marcas, pero una solución fiable necesita más puntos, varios objetos, cobertura espacial y, preferiblemente, validación con imágenes no usadas en el ajuste.

La herramienta compara proyecciones equidistante, equisólida, ortográfica, estereográfica y polinómica y ambas paridades. Evalúe BIC, residuos de entrenamiento/validación, distribución espacial y coherencia física; no elija solo el RMS menor.

## 6. Verificar y activar la geometría

La salida incluye `calibration.json`, `pixel_geometry.py`, medidas, residuos, overlays, rejillas e informe. Inspeccione cénit, horizonte científico, extremos y tomas independientes. Conserve todo el expediente fuera del repositorio y copie solo los dos archivos operativos:

```bash
mkdir -p calibracion/activa/geometria
cp RUTA/RESULTADOS/calibration.json calibracion/activa/geometria/
cp RUTA/RESULTADOS/pixel_geometry.py calibracion/activa/geometria/
```

## 7. Crear referencias de cielo despejado y Luna

Prepare dos carpetas de trabajo con fotografías propias, uniformes en tamaño/procesado:

- cielo despejado sin Luna;
- cielo despejado con Luna, cubriendo varias fases, alturas y noches.

Genere primero las referencias base:

```bash
.venv/bin/python tools/calibration/referencias_nubes/calcular_referencias_nubes.py \
  --geometry calibracion/activa/geometria/pixel_geometry.py \
  --clear-images RUTA/DESPEJADO_SIN_LUNA \
  --moon-images RUTA/DESPEJADO_CON_LUNA \
  --output RUTA/RESULTADOS/referencia_base \
  --moon-output RUTA/RESULTADOS/modelo_lunar_temporal
```

Después puede generar el modelo lunar angular final usando la referencia base validada:

```bash
.venv/bin/python tools/calibration/referencias_nubes/generar_modelo_lunar_angular.py \
  --geometry calibracion/activa/geometria/pixel_geometry.py \
  --clear-images RUTA/DESPEJADO_SIN_LUNA \
  --moon-images RUTA/DESPEJADO_CON_LUNA \
  --base-reference RUTA/RESULTADOS/referencia_base \
  --output RUTA/RESULTADOS/nubes_rb_global_angular \
  --moon-output RUTA/RESULTADOS/modelo_lunar_angular
```

Revise manifiestos, imágenes rechazadas y diagnósticos. Copie el conjunto validado a `calibracion/activa/nubes_rb_global_angular/`. Nunca use referencias de otra cámara o sitio.

## 8. Activar y validar productos

Active cobertura nubosa y depuración sobre una muestra pequeña. Compare visualmente máscaras frente a noches despejadas, nubosas y con Luna. Ajuste umbrales con datos propios, documente la versión de cada referencia y solo entonces active brillo/frecuencia y cierre nocturno. [INSTALAR_CALIBRACION.md](../calibracion/INSTALAR_CALIBRACION.md) resume los archivos operativos.
