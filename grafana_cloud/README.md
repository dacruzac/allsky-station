# Visualización opcional con Grafana Cloud

Este módulo publica series temporales y, opcionalmente, imágenes de consulta. Lee CSV y productos ya almacenados; no controla la cámara ni forma parte del núcleo científico. Su desactivación, un token caducado o la pérdida de red no interrumpen la adquisición local.

1. Copie `config/config.example.env` como `config/grafana_cloud.env` y complete rutas, zona IANA, identificador, endpoint y credenciales de escritura.
2. Mantenga el archivo real fuera de Git y con permisos `600`.
3. Ejecute primero el exportador en primer plano y compruebe el cursor/registro.
4. Importe `dashboard/estacion_allsky_dashboard.json` y adapte la fuente de datos.
5. Solo después instale las unidades renderizadas según [`docs/system-services.md`](../docs/system-services.md), nunca los archivos con tokens `@...@` directamente.

La publicación de imágenes usa `config/images.example.env` y credenciales independientes para almacenamiento de objetos. Es opcional incluso cuando las métricas están activas. Consulte [dashboard/README.md](dashboard/README.md) para actualizar un panel ya existente sin guardar el token en disco.
