# Mantenimiento y resolución de problemas

## Comprobaciones periódicas

- Limpie e inspeccione la ventana óptica sin mover cámara ni objetivo.
- Vigile espacio, temperatura interior/CPU y crecimiento de registros.
- Compare la rejilla geométrica después de golpes, desmontajes o cambios de enfoque.
- Verifique que la copia remota ha finalizado antes de confiar en la retención automática.
- Revise candidatos y productos; una salida automática no confirma la naturaleza física de un objeto.

## Diagnóstico rápido

| Síntoma | Comprobación |
|---|---|
| No hay imagen | `rpicam-still`, cable de cámara, permisos y proceso que ya usa la cámara |
| BME280 ausente | I²C habilitado, `i2cdetect -y 1`, dirección 0x76/0x77 |
| TSL2591 no responde | alimentación, bus I²C y dependencia Adafruit |
| Viento siempre nulo | GPIO configurado, contacto seco, pulsos por vuelta y debounce |
| Productos sin geometría | ruta activa, `calibration.json`, `pixel_geometry.py` y perfil cargado |
| Backup no avanza | `rclone config`, remoto, red, permisos y log de backup |
| Grafana vacío | perfil, tokens, conectividad y cursores del exportador; la adquisición local sigue siendo independiente |
| Disco lleno | vídeo crudo, retención, copias verificadas y caché; no elimine originales sin respaldo |

La herramienta web de enfoque en `mantenimiento/enfoque_camara/` es auxiliar y debe exponerse solo en una red controlada. No la publique directamente en Internet.
