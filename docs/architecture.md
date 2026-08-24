# Arquitectura

El servicio de adquisición constituye el núcleo operativo. Determina el modo de iluminación, controla la cámara, consulta de forma independiente los sensores activados y escribe imágenes y CSV en almacenamiento local. La pérdida de red o el fallo de un sensor no detienen las demás lecturas ni el ciclo de adquisición.

Los trabajos diferidos consumen archivos ya almacenados y producen mapas, resúmenes, gráficas, timelapses, informes y candidatos. No controlan la cámara. `cron` aporta planificación y reintentos; su fallo no detiene la adquisición principal.

```text
cámara + sensores
       │
       ▼
adquisición ──► originales locales ──► procesado diferido ──► productos
       │                                      │                    │
       └──── CSV/estado                        ├─ detectores         ├─ copia opcional
                                              └─ informes           └─ Grafana opcional
```

Cada ciclo observacional dura 24 horas desde `ESTACION_ALLSKY_NIGHT_START_HOUR` y se almacena dentro del mes correspondiente. No debe confundirse con el modo NOCHE, definido por los umbrales solares del código. Los originales nunca se sustituyen por los productos derivados.

La versión 1.0 conserva la estrategia validada de fotografía periódica con un módulo de vídeo opcional. En la configuración mixta, la grabación puede utilizar los intervalos disponibles sin retrasar la adquisición fotográfica prioritaria. La cadencia fotográfica se parametriza. La implementación incluida no debe presentarse como un motor genérico de vídeo exclusivo: esa modalidad requeriría adaptar el planificador y validarlo.
