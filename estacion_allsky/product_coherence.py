"""Coherencia transaccional de los productos científicos nocturnos.

El CSV mensual, el mapa y el CSV horario se almacenan por separado. Este
manifiesto mínimo evita ensamblar en un informe resultados de ejecuciones
distintas sin modificar ninguno de los cálculos científicos.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping


SCHEMA_VERSION = 1


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _summary_digest(summary: Mapping[str, object]) -> str:
    payload = json.dumps(
        {str(key): str(value) for key, value in summary.items()},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def remove_manifest(path: Path) -> None:
    """Invalidar un ensamblado anterior sin borrar sus productos diagnósticos."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def write_manifest(
    path: Path,
    *,
    product: str,
    night_id: str,
    hourly_csv: Path,
    summary: Mapping[str, object],
    map_path: Path,
) -> None:
    """Publicar atómicamente la identidad del conjunto científico cerrado."""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "product": product,
        "night_id": night_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "hourly_csv_name": hourly_csv.name,
        "hourly_csv_sha256": _file_digest(hourly_csv),
        "summary_sha256": _summary_digest(summary),
        "map_name": map_path.name,
        "map_sha256": _file_digest(map_path),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent, text=True
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as destination:
            json.dump(payload, destination, ensure_ascii=False, indent=2)
            destination.write("\n")
            destination.flush()
            os.fsync(destination.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def validate_manifest(
    path: Path,
    *,
    product: str,
    night_id: str,
    hourly_csv: Path,
    summary: Mapping[str, object] | None,
    map_path: Path | None,
) -> tuple[bool, str]:
    """Comprobar que resumen, fuente horaria y mapa son el mismo cierre."""
    if summary is None or str(summary.get("night_id", "")) != night_id:
        return False, "resumen ausente o perteneciente a otra noche"
    if map_path is None or not map_path.is_file():
        return False, "mapa ausente"
    if not hourly_csv.is_file():
        return False, "CSV horario ausente"
    if not path.is_file():
        return False, "manifiesto de coherencia ausente"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        matches = (
            payload.get("schema_version") == SCHEMA_VERSION
            and payload.get("product") == product
            and payload.get("night_id") == night_id
            and payload.get("hourly_csv_name") == hourly_csv.name
            and payload.get("map_name") == map_path.name
            and payload.get("hourly_csv_sha256") == _file_digest(hourly_csv)
            and payload.get("summary_sha256") == _summary_digest(summary)
            and payload.get("map_sha256") == _file_digest(map_path)
        )
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return False, "manifiesto ilegible"
    return (True, "coherente") if matches else (False, "productos de ejecuciones distintas")
