# Productos científicos

Los módulos científicos trabajan con fotografías ya almacenadas y una calibración propia. Su ejecución no debe bloquear el servicio de adquisición.

- **Cobertura nubosa instantánea:** porcentaje asociado a una fotografía, calculado únicamente en modo NOCHE.
- **Frecuencia espacial de nubosidad nocturna:** acumulación que expresa con qué frecuencia cada región fue clasificada como nubosa.
- **Brillo instrumental relativo del cielo:** producto temporal y espacial tras excluir nubes y región lunar. No constituye fotometría absoluta.
- **Iluminancia TSL2591:** medida independiente en lux y canales del sensor; tampoco constituye fotometría astronómica absoluta.
- **Mapas, gráficas, resúmenes, timelapses e informes:** productos derivados regenerables a partir de originales y CSV.
- **Candidatos transitorios:** salidas automáticas compatibles con trazas rápidas u objetos móviles lentos. La clasificación automática no determina por sí sola la naturaleza física del objeto.

Los lanzadores de la raíz (`generar_brillo_nocturno.py`, `generar_productos_noche.py`, `generar_timelapse_nocturno.py` y `detectar_meteoros.py`) aceptan los alcances usados por las tareas de ejemplo en `system/estacion-allsky.cron`. Ejecútelos primero sobre una copia pequeña o un ciclo cerrado y revise sus registros.

Para reprocesar, conserve los originales y genere de nuevo solo la rama de productos. No edite ni sobrescriba las imágenes científicas originales.
