# Operación habitual

1. Compruebe espacio, hora, cámara y sensores tras cada intervención física.
2. Mantenga la adquisición como servicio independiente.
3. Ejecute procesado, detectores, informes, copia y retención mediante tareas separadas.
4. Revise `runtime/logs`, el CSV del ciclo actual y los productos cerrados.
5. No elimine originales hasta que la copia remota haya sido verificada según la política implementada.

La pérdida de red no debe detener la observación. En el perfil mixto validado, la grabación de vídeo comienza solo cuando queda margen suficiente antes de la siguiente fotografía, sin retrasar la adquisición fotográfica prioritaria, y se suspende si la nubosidad ponderada supera el límite configurado. Los vídeos crudos se conservan localmente y no se copian al destino remoto general; los candidatos procesados sí pueden formar parte de la copia selectiva.

Consulte [system-services.md](system-services.md) para la automatización y [maintenance.md](maintenance.md) para comprobaciones y fallos habituales. El resumen [OPERACION.md](../OPERACION.md) enlaza estas guías sin incorporar datos de una instalación real.
