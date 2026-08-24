"""Aplica retenciones locales sin borrar nunca datos no verificados en Drive."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.modules.logging_utils import exclusive_lock, get_logger
from app.modules.noches import list_nights, night_window, normalize_datetime, parse_night_id, paths_for_night


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Limpia datos locales conforme a las retenciones configuradas.")
    parser.add_argument("--dry-run", action="store_true", help="Solo informa; no elimina ningun archivo.")
    return parser.parse_args()


def older_than_night_retention(night_id: str, now: datetime) -> bool:
    return now >= night_window(night_id)[1] + timedelta(days=config.LOCAL_OBSERVATION_RETENTION_DAYS)


def remove_path(path: Path, dry_run: bool, logger, label: str) -> bool:
    if not path.exists():
        return False
    if dry_run:
        logger.info("SIMULACION eliminar %s: %s", label, path)
        return True
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        logger.info("Eliminado %s: %s", label, path)
        return True
    except OSError as exc:
        logger.error("No se pudo eliminar %s %s: %s", label, path, exc)
        return False


def cleanup_observations(now: datetime, dry_run: bool, logger) -> dict[str, int]:
    result = {"deleted": 0, "unverified": 0}
    root = config.OBSERVATIONS_ROOT.resolve()
    for night_id in list_nights():
        if not older_than_night_retention(night_id, now):
            continue
        paths = paths_for_night(night_id)
        try:
            paths.root.resolve().relative_to(root)
        except ValueError:
            logger.error("Ruta de noche fuera de observaciones; se omite: %s", paths.root)
            continue
        if not paths.gdrive_marker.is_file():
            result["unverified"] += 1
            logger.warning("Se conserva noche vencida sin verificacion Drive: %s", night_id)
            continue
        if remove_path(paths.root, dry_run, logger, f"noche local {night_id}"):
            result["deleted"] += 1
    return result


def _month_after(value: date) -> date:
    return date(value.year + 1, 1, 1) if value.month == 12 else date(value.year, value.month + 1, 1)


def _monthly_summary_marker(path: Path) -> Path:
    prefix, _month_id = path.stem.rsplit("_", 1)
    return path.parent / f".{prefix}_gdrive_verificado.ok"


def cleanup_monthly_brightness(now: datetime, dry_run: bool, logger) -> dict[str, int]:
    """Eliminar resúmenes mensuales antiguos únicamente tras verificar Drive."""
    result = {"deleted": 0, "unverified": 0}
    for month_dir in sorted(config.OBSERVATIONS_ROOT.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]")):
        try:
            month_start = datetime.strptime(month_dir.name, "%Y-%m").date()
        except ValueError:
            continue
        cutoff = _month_after(month_start) + timedelta(days=config.MONTHLY_BRIGHTNESS_RETENTION_DAYS)
        if now.date() < cutoff:
            continue
        summary = month_dir / f"brillo_nocturno_{month_dir.name}.csv"
        if not summary.is_file():
            continue
        marker = month_dir / ".brillo_nocturno_gdrive_verificado.ok"
        if not marker.is_file():
            result["unverified"] += 1
            logger.warning("Se conserva resumen mensual sin verificación Drive: %s", summary)
            continue
        if remove_path(summary, dry_run, logger, "resumen mensual de brillo"):
            result["deleted"] += 1
            remove_path(marker, dry_run, logger, "marcador de resumen mensual")
    return result


def cleanup_monthly_station_summaries(now: datetime, dry_run: bool, logger) -> dict[str, int]:
    """Eliminar resumen_mes solo tras comprobar ese archivo en Drive."""
    result = {"deleted": 0, "unverified": 0}
    for month_dir in sorted(config.OBSERVATIONS_ROOT.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]")):
        try:
            month_start = datetime.strptime(month_dir.name, "%Y-%m").date()
        except ValueError:
            continue
        cutoff = _month_after(month_start) + timedelta(days=config.MONTHLY_BRIGHTNESS_RETENTION_DAYS)
        if now.date() < cutoff:
            continue
        summary = month_dir / f"resumen_mes_{month_dir.name}.csv"
        if not summary.is_file():
            continue
        marker = _monthly_summary_marker(summary)
        if not marker.is_file():
            result["unverified"] += 1
            logger.warning("Resumen mensual conservado sin verificar en Drive: %s", summary)
            continue
        if remove_path(summary, dry_run, logger, "resumen mensual de estación"):
            result["deleted"] += 1
            remove_path(marker, dry_run, logger, "marcador de resumen mensual")
    return result


def cleanup_runtime_transients(now: datetime, dry_run: bool, logger) -> int:
    removed = 0
    cutoff = now.timestamp() - config.RUNTIME_TRANSIENT_RETENTION_DAYS * 86400
    short_lived_caches = (config.BRIGHTNESS_MAP_CACHE_ROOT, config.CLOUD_FREQUENCY_CACHE_ROOT)
    brightness_cutoff = now.timestamp() - config.BRIGHTNESS_MAP_CACHE_RETENTION_DAYS * 86400
    for directory in (config.CACHE_ROOT, config.TMP_ROOT):
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            if not path.is_file():
                continue
            path_cutoff = brightness_cutoff if any(path.is_relative_to(cache) for cache in short_lived_caches) else cutoff
            if path.stat().st_mtime < path_cutoff:
                removed += int(remove_path(path, dry_run, logger, "temporal runtime"))
    return removed


def run(now: datetime | None = None, dry_run: bool = False) -> int:
    logger = get_logger("retencion", "retencion.log")
    now = normalize_datetime(now)
    with exclusive_lock("retencion.lock", logger, 24) as acquired:
        if not acquired:
            return 0
        observations = cleanup_observations(now, dry_run, logger)
        monthly_brightness = cleanup_monthly_brightness(now, dry_run, logger)
        monthly_station = cleanup_monthly_station_summaries(now, dry_run, logger)
        runtime_removed = cleanup_runtime_transients(now, dry_run, logger)
        logger.info(
            "Retencion completada%s: noches=%s, noches_sin_verificar=%s, resúmenes_mensuales=%s, resúmenes_sin_verificar=%s, temporales=%s",
            " (simulacion)" if dry_run else "",
            observations["deleted"], observations["unverified"],
            monthly_brightness["deleted"] + monthly_station["deleted"],
            monthly_brightness["unverified"] + monthly_station["unverified"], runtime_removed,
        )
    return 0


def main() -> int:
    args = parse_args()
    return run(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
