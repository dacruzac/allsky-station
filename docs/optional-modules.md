# Módulos y dependencias opcionales

| Componente | Estado | Dependencias adicionales | Interruptor principal |
|---|---|---|---|
| Adquisición fotográfica | núcleo | `rpicam-still` | `ESTACION_ALLSKY_ENABLE_ACQUISITION` |
| BME280 exterior/interior | opcional individual | I²C, `RPi.bme280`, `smbus2` | `...ENABLE_BME280_EXTERNAL/INTERNAL` |
| TSL2591 | opcional | I²C, biblioteca Adafruit | `...ENABLE_TSL2591` |
| Anemómetro | opcional | GPIO, `gpiozero` | `...ENABLE_WIND` y `...ENABLE_ANEMOMETER` |
| Vídeo oportunista | opcional | `rpicam-vid`, `ffmpeg`, espacio local | `...METEOR_VIDEO_ENABLED` |
| Cobertura nubosa | opcional calibrado | geometría y referencias propias | `...ENABLE_CLOUD_COVER` |
| Brillo relativo y mapas | opcional calibrado | geometría y clasificación de nubes | `...ENABLE_BRIGHTNESS_MAP` |
| Frecuencia de nubosidad | opcional calibrado | máscaras nocturnas | `...ENABLE_CLOUD_FREQUENCY` |
| Detectores en foto/vídeo | opcional diferido | OpenCV y vídeo si procede | interruptores `...METEOR_*_ENABLED` |
| Informes y productos locales | opcional diferido | pandas/matplotlib/Pillow | `...ENABLE_LOCAL_PRODUCTS` |
| Copia externa | opcional | `rclone` configurado | `...ENABLE_GDRIVE_BACKUP` |
| Grafana Cloud | opcional externo | cuenta, tokens y red | perfil propio de `grafana_cloud` |
| Vídeo programado de evento | opcional puntual | cámara y espacio local | `...SOLAR_ECLIPSE_VIDEO_ENABLED` |

Los sensores fallan de manera independiente. Grafana, copia, informes y detectores consumen datos ya disponibles o estado publicado; desactivarlos no impide la captura local. No active tareas cron de un módulo que no vaya a utilizar, aunque el ejecutable termine limpiamente al detectar su interruptor desactivado.
