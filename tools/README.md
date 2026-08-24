# Herramientas auxiliares

- `calibration/geometria/`: ajuste del círculo fisheye, marcado celeste multiobjeto, comparación de modelos, residuos, overlays y rejillas; genera la solución operativa.
- `calibration/referencias_nubes/`: generación de referencias despejadas y modelo lunar angular para los métodos de nubosidad de una cámara calibrada.
- `../mantenimiento/enfoque_camara/`: previsualización web temporal para enfoque y encuadre.
- `../system/`: generación de servicios y gestión acotada de las tareas cron.
- `../scripts/validate_installation.py`: comprobación estática del perfil y dependencias externas.
- `../scripts/check_publication.py`: control preventivo de secretos, datos y archivos grandes.

Las herramientas científicas no sustituyen la validación de cada instalación. Ejecútelas sobre copias de las imágenes y conserve sus diagnósticos junto con la versión del código utilizada.
