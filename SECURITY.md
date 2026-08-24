# Seguridad

No publique una vulnerabilidad o una credencial expuesta en una incidencia pública. Use el canal privado de seguridad del repositorio de GitHub cuando esté disponible.

La rama mantenida es la versión estable más reciente. Este proyecto controla hardware, almacenamiento y procesos de larga duración: pruebe los cambios sin acceso a datos de producción y revise especialmente comandos externos, rutas, permisos, servicios y retención.

Antes de compartir diagnósticos, elimine coordenadas, nombres de estación, rutas/usuarios, direcciones de red, URLs, tokens, identificadores de cuentas y observaciones. Si un secreto se expone, revóquelo y regenérelo aunque después se borre del archivo o historial.

Ejecute `python scripts/check_publication.py` antes de cada push o Release. El control automático ayuda, pero no sustituye la revisión manual de [docs/security-publication-checklist.md](docs/security-publication-checklist.md).
