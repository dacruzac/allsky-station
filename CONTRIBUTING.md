# Contribuir

Las correcciones y mejoras son bienvenidas bajo GNU GPL v3.0. Abra cambios pequeños y explique el hardware/módulo afectado sin adjuntar datos que identifiquen una instalación.

Antes de proponer un cambio:

```bash
./install.sh --dev
.venv/bin/python -m pytest -q
.venv/bin/python scripts/check_publication.py
```

No incluya perfiles reales, coordenadas, calibraciones, máscaras, referencias de cielo, observaciones, logs, vídeos ni credenciales. Use fixtures sintéticos con fechas y valores ficticios. Documente cualquier nueva variable en `configuracion/estacion-allsky.env.example` y mantenga desactivados por defecto los módulos que requieran calibración, red o hardware opcional.
