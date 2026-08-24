"""Genera el timelapse NOCHE al terminar el modo nocturno, una sola vez."""

from __future__ import annotations

import argparse
from datetime import datetime
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.modules.limpieza_datos import read_original_csvs
from app.modules.logging_utils import exclusive_lock, get_logger
from app.modules.noches import last_closed_night, night_id_for_datetime, paths_for_night, write_marker
from app.modules.timelapse import ensure_nocturnal_timelapse, observation_images


def _automatic_video_window_active(night_id: str, logger) -> bool:
    """Avoid CPU-heavy encoding while the current night's video can still run."""
    if not config.METEOR_VIDEO_ENABLED or night_id != night_id_for_datetime():
        return False
    try:
        from estacion_allsky.astronomy import get_solar_altitude

        altitude = float(get_solar_altitude(datetime.now()))
    except Exception:
        logger.exception(
            "No se pudo comprobar la altura solar antes del timelapse; se reintentara"
        )
        return True
    if altitude <= config.METEOR_VIDEO_MAX_SOLAR_ALTITUDE_DEG:
        logger.info(
            "Video automatico aun activo (altura solar %.2f <= %.2f); "
            "timelapse aplazado",
            altitude,
            config.METEOR_VIDEO_MAX_SOLAR_ALTITUDE_DEG,
        )
        return True
    return False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Genera el timelapse NOCHE cuando la noche actual ya ha terminado."
    )
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--date", help="Noche YYYY-MM-DD; por defecto, la noche actual.")
    target.add_argument("--last-closed-night", action="store_true")
    parser.add_argument("--force", action="store_true", help="Regenera aunque ya exista.")
    return parser.parse_args()


def generate_if_finished(night_id: str, force: bool = False) -> int:
    logger = get_logger("timelapse_nocturno", "productos_nocturnos.log")
    if not config.ENABLE_LOCAL_PRODUCTS:
        logger.info("Productos locales desactivados por configuracion")
        return 0
    paths = paths_for_night(night_id)
    output = paths.products / f"timelapse_{night_id}.mp4"
    if output.is_file() and output.stat().st_size > 0 and not force:
        logger.info("Timelapse NOCHE ya existente: %s", output)
        return 0
    if not paths.csv_path.is_file():
        logger.info("Aun no existe CSV para la noche %s", night_id)
        return 0
    if _automatic_video_window_active(night_id, logger):
        return 0

    with exclusive_lock("timelapse_nocturno.lock", logger, config.TIMELAPSE_LOCK_STALE_HOURS) as acquired:
        if not acquired:
            return 0
        data, _, notes = read_original_csvs([paths.csv_path], night_id)
        if data.empty or "mode" not in data.columns:
            logger.warning("No se puede determinar el fin de NOCHE para %s", night_id)
            return 0
        ordered = data.sort_values("_timestamp")
        modes = ordered["mode"].astype("string").str.strip().str.upper()
        if (modes == config.MODE_NIGHT).sum() == 0:
            logger.info("No hay capturas NOCHE todavia para %s", night_id)
            return 0
        if modes.iloc[-1] == config.MODE_NIGHT:
            logger.info("El modo NOCHE sigue activo para %s", night_id)
            return 0
        images = observation_images(ordered, paths.images, config.MODE_NIGHT)
        paths.products.mkdir(parents=True, exist_ok=True)
        created, message = ensure_nocturnal_timelapse(
            paths.images, paths.products, night_id, images, force=force
        )
        if created is None:
            logger.error("No se genero timelapse NOCHE para %s: %s", night_id, message)
            return 1
        write_marker(paths.products / "timelapse_noche_generado.ok", "generar_timelapse_nocturno.py", "completed")
        logger.info("Timelapse NOCHE generado: %s. Notas: %s", created, " | ".join(notes) or "ninguna")
        return 0


def main() -> int:
    args = parse_args()
    if args.date:
        night_id = args.date
    elif args.last_closed_night:
        night_id = last_closed_night()
        if not night_id:
            get_logger("timelapse_nocturno", "productos_nocturnos.log").info(
                "No hay una noche cerrada disponible para reintentar el timelapse"
            )
            return 0
    else:
        night_id = night_id_for_datetime()
    return generate_if_finished(night_id, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
