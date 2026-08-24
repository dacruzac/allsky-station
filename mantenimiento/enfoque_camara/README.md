# Enfoque manual de la cámara all-sky

Utilidad de mantenimiento independiente del observatorio. Muestra en la misma
pantalla una vista general y una ampliación seleccionable. No escribe imágenes,
CSV, calibraciones ni productos: el último fotograma solo permanece en memoria.

## Uso en la Raspberry Pi

Desde la raíz de su clon:

```bash
sudo systemctl stop estacion-allsky.service
python3 mantenimiento/enfoque_camara/focus_preview.py
```

La terminal mostrará una dirección como `http://IP_DE_LA_RASPBERRY:8000`. Ábrela en
un móvil o portátil conectado a la misma red. Toca cualquier punto de la vista
general para centrar allí el recuadro ampliado. Los botones permiten elegir una
ampliación de 4×, 6× o 10×.

Al terminar, pulsa `Ctrl+C`. La utilidad cierra `rpicam-vid` y libera el bloqueo
de cámara. Después puedes recuperar el funcionamiento normal con:

```bash
sudo systemctl start estacion-allsky.service
```

## Protecciones

- Si `estacion-allsky.service` está activo, la utilidad termina y muestra el
  comando que debe ejecutarse para detenerlo; nunca lo detiene por sí sola.
- Mantiene un `flock` exclusivo y no bloqueante sobre
  `runtime/locks/camera.lock`, exactamente el mismo archivo utilizado por la
  adquisición normal. Una segunda instancia falla inmediatamente.
- El bloqueo y el proceso de cámara se liberan al salir normalmente, con
  `Ctrl+C`, con `SIGTERM` o ante un error de arranque.
- No hay unidad systemd, tarea cron ni integración de inicio automático para
  esta herramienta.
- El servidor no tiene autenticación: úsalo únicamente en una red local de
  confianza y ciérralo al terminar el mantenimiento.

## Ajustes propios de esta herramienta

La cadencia inicial solicitada está definida dentro del script, sin tocar la
configuración de producción:

```python
FOCUS_PREVIEW_INTERVAL_SEC = 2.0
```

Se puede cambiar solo para una ejecución, por ejemplo:

```bash
python3 mantenimiento/enfoque_camara/focus_preview.py --interval 3 --port 8080
```

La captura predeterminada usa `rpicam-vid` en MJPEG a 1280×960, selección
automática del modo de sensor, una imagen cada 2 segundos, exposición de
`500000 µs` y ganancia 4. Ajuste resolución, `--sensor-mode`, exposición y
ganancia para su cámara; por ejemplo:

```bash
python3 mantenimiento/enfoque_camara/focus_preview.py --interval 1 \
  --shutter-us 500000 --gain 4 --sensor-mode "MODO_VALIDADO"
```

El tiempo de exposición no puede superar el intervalo entre fotogramas. No dé
por válido un modo de sensor hasta comprobar que conserva el círculo fisheye.

Ejecuta `python3 mantenimiento/enfoque_camara/focus_preview.py --help` para ver
las opciones de resolución, modo de sensor, puerto y nombre de servicio.
