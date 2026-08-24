"""Lanzador aislado para mapas horarios y resÃºmenes nocturnos de brillo."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.modules.logging_utils import exclusive_lock, get_logger
from app.modules.noches import night_id_for_datetime, normalize_datetime
from estacion_allsky.brightness_products import finalize_nightly_brightness, process_hourly_window
from estacion_allsky.cloud_frequency_products import (
    finalize_nightly_cloud_frequency,
    process_hourly_cloud_frequency,
)


def _parse_window_start(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "La hora debe tener formato YYYY-MM-DDTHH:00"
        ) from exc
    parsed = normalize_datetime(parsed)
    if parsed.minute != 0 or parsed.second != 0 or parsed.microsecond != 0:
        raise argparse.ArgumentTypeError("La ventana debe comenzar exactamente a HH:00")
    return parsed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Genera los Ã­ndices horarios y el resumen nocturno de brillo."
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--current-window",
        action="store_true",
        help="Procesa la Ãºltima hora completa, para usar desde cron.",
    )
    target.add_argument(
        "--window-start",
        type=_parse_window_start,
        metavar="YYYY-MM-DDTHH:00",
        help="Regenera una ventana horaria concreta.",
    )
    target.add_argument(
        "--summary-night",
        metavar="YYYY-MM-DD",
        help="Regenera solo el resumen leyendo su CSV horario.",
    )
    return parser.parse_args()


def _last_complete_hour() -> datetime:
    now = normalize_datetime()
    return now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)


def main() -> int:
    args = parse_args()
    logger = get_logger("brillo_nocturno", "brillo_nocturno.log")
    if not config.BRIGHTNESS_MAP_ENABLED and not config.CLOUD_FREQUENCY_ENABLED:
        logger.info("Mapas de brillo desactivados por configuraciÃ³n")
        return 0

    with exclusive_lock(
        "brightness_map.lock", logger, stale_hours=config.BRIGHTNESS_MAP_LOCK_STALE_HOURS
    ) as acquired:
        if not acquired:
            return 0
        try:
            if args.summary_night:
                if config.BRIGHTNESS_MAP_ENABLED:
                    summary, nightly_map = finalize_nightly_brightness(args.summary_night, logger)
                    logger.info("Resumen nocturno de brillo actualizado: %s; mapa: %s", summary, nightly_map)
                if config.CLOUD_FREQUENCY_ENABLED:
                    cloud_summary, cloud_map = finalize_nightly_cloud_frequency(args.summary_night, logger)
                    logger.info("Resumen nocturno de nubosidad actualizado: %s; mapa: %s", cloud_summary, cloud_map)
                return 0
            window_start = args.window_start if args.window_start else _last_complete_hour()
            night_id = night_id_for_datetime(window_start)
            if not config.BRIGHTNESS_MAP_ENABLED:
                cloud_result = process_hourly_cloud_frequency(night_id, window_start, logger)
                logger.info(
                    "Ventana de nubosidad completada: %s (%s máscaras)",
                    cloud_result["window_start"], cloud_result["number_of_images_used"],
                )
                return 0
            result = process_hourly_window(night_id, window_start, logger)
            logger.info(
                "Ventana de brillo completada: %s (%s imÃ¡genes, global=%s)",
                result["window_start"],
                result["number_of_images_used"],
                result["quality_flag_moon_excluded"],
            )
            if config.CLOUD_FREQUENCY_ENABLED:
                cloud_result = process_hourly_cloud_frequency(night_id, window_start, logger)
                logger.info(
                    "Ventana de nubosidad completada: %s (%s máscaras)",
                    cloud_result["window_start"], cloud_result["number_of_images_used"],
                )
            return 0
        except ValueError as exc:
            # Fuera del modo NOCHE es normal que no haya muestras.  Esta salida
            # correcta evita alarmas y no afecta al servicio de adquisiciÃ³n.
            if "No se encontraron capturas nocturnas" in str(exc):
                logger.info("Ventana sin muestras NOCHE; no se publica brillo: %s", exc)
                return 0
            logger.exception("Ventana de brillo invÃ¡lida: %s", exc)
            return 1
        except Exception:
            logger.exception("Error auxiliar al calcular brillo; la adquisiciÃ³n continÃºa")
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
