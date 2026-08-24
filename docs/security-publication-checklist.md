# Lista de seguridad antes de publicar

Ejecute desde la raíz del árbol que se va a etiquetar:

```bash
python scripts/check_publication.py
python -m pytest -q
git status --short
git ls-files
```

Revise además manualmente:

- ausencia de perfiles `.env` reales, tokens, contraseñas, cookies, claves SSH/TLS y configuraciones de `rclone`;
- ausencia de IP/SSID/hostname, rutas/usuarios personales, URLs privadas o identificadores del emplazamiento;
- ausencia de geometrías, coordenadas, máscaras, referencias despejadas y parámetros de cámara de producción;
- ausencia de observaciones, CSV de campaña, logs, diagnósticos, imágenes, vídeos, cachés y copias históricas;
- tamaño y procedencia/licencia de cualquier recurso no textual necesario;
- contenido de `git ls-files`, no solo lo visible en el explorador;
- historial remoto vacío o creado únicamente desde este árbol saneado;
- autoría/CITATION y URL pública correctas;
- tests y auditoría ejecutados sobre el mismo commit que recibirá `v1.0.0`.

Si una credencial estuvo alguna vez expuesta, borrarla no basta: revóquela, regenérela y no reutilice ese historial. Para la primera publicación cree un repositorio remoto vacío y empuje únicamente el commit inicial saneado.
