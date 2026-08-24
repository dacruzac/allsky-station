# Organización de datos

La raíz de observaciones se mantiene fuera del código. Conceptualmente:

```text
observaciones/
└── AAAA-MM/
    └── AAAA-MM-DD/          ciclo de 24 h desde NIGHT_START_HOUR
        ├── imagenes/        fotografías originales
        ├── videos/          vídeo crudo opcional
        ├── datos/           CSV y resúmenes de adquisición
        ├── productos/       mapas, gráficas, timelapses e informes
        └── Candidatos_meteoros/  candidatos separados de productos generales
```

Los nombres anteriores son los usados por el código; algunas instalaciones actualizadas pueden conservar rutas heredadas que los lectores siguen reconociendo. No versione observaciones ni modifique originales durante el procesado. `runtime/` contiene registros, locks, caché y estado reiniciable; tampoco pertenece al repositorio.
