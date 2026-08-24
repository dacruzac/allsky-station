"""Procesa por la mañana las trazas candidatas de la noche observacional."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.modules.logging_utils import exclusive_lock, get_logger
from app.modules.noches import (
    last_closed_night,
    list_nights,
    migrate_legacy_meteor_candidates,
    night_id_for_datetime,
    paths_for_night,
    write_marker,
)
from estacion_allsky.meteor_detection import detect_night
from estacion_allsky.meteor_video_detection import detect_videos_night


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detecta candidatos de meteoros al terminar NOCHE y CREPUSCULO."
    )
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--date", help="Noche observacional YYYY-MM-DD")
    target.add_argument(
        "--current-night",
        action="store_true",
        help="Noche observacional actual (opción usada por cron).",
    )
    target.add_argument(
        "--last-closed-night",
        action="store_true",
        help="Ultima noche observacional cerrada (para reintentos vespertinos).",
    )
    target.add_argument(
        "--recover-pending",
        action="store_true",
        help="Procesa la noche cerrada más antigua que aún no tenga marcadores.",
    )
    parser.add_argument("--force", action="store_true", help="Reanaliza aunque exista el marcador.")
    return parser.parse_args()


def _night_modes_finished(csv_path: Path) -> bool:
    """Require daytime to have begun before analysing the completed night."""
    try:
        with csv_path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    except OSError:
        return False
    modes = [row.get("mode", "").strip().upper() for row in rows if row.get("mode", "").strip()]
    searchable = {config.MODE_NIGHT, config.MODE_TWILIGHT}
    return bool(modes and any(mode in searchable for mode in modes) and modes[-1] not in searchable)


def run(night_id: str, force: bool = False) -> int:
    logger = get_logger("detector_meteoros", "meteor_detection.log")
    if not config.METEOR_DETECTION_ENABLED and not config.METEOR_VIDEO_DETECTION_ENABLED:
        logger.info("Detector de meteoros desactivado por configuración")
        return 0
    paths = paths_for_night(night_id)
    if not paths.csv_path.is_file():
        logger.info("Aún no existe CSV para la noche %s", night_id)
        return 0
    if migrate_legacy_meteor_candidates(paths):
        logger.info(
            "Candidatos migrados a la raíz de la noche para %s: %s",
            night_id,
            paths.meteor_candidates,
        )
    if not _night_modes_finished(paths.csv_path):
        logger.info("NOCHE/CREPUSCULO aún no ha terminado para %s", night_id)
        return 0
    output_dir = paths.meteor_candidates
    image_marker = output_dir / "deteccion_meteoros.ok"
    video_marker = output_dir / "videos" / "deteccion_videos_meteoros.ok"
    image_error_marker = output_dir / "deteccion_meteoros.error"
    video_error_marker = output_dir / "videos" / "deteccion_videos_meteoros.error"
    images_done = (not config.METEOR_DETECTION_ENABLED) or image_marker.exists()
    videos_done = (not config.METEOR_VIDEO_DETECTION_ENABLED) or video_marker.exists()
    if images_done and videos_done and not force:
        logger.info("Meteoros de fotos y video ya procesados para %s", night_id)
        return 0

    # These are the same locks used by the two timelapse paths. Acquiring all
    # of them makes the detector yield rather than competing for CPU or disk.
    with exclusive_lock("meteor_detection.lock", logger, config.METEOR_DETECTION_LOCK_STALE_HOURS) as detector_lock:
        if not detector_lock:
            return 0
        with exclusive_lock("local_products.lock", logger, config.TIMELAPSE_LOCK_STALE_HOURS) as products_lock:
            if not products_lock:
                logger.info("Se omite %s: productos/timelapse de ciclo completo activos", night_id)
                return 0
            with exclusive_lock("timelapse_nocturno.lock", logger, config.TIMELAPSE_LOCK_STALE_HOURS) as timelapse_lock:
                if not timelapse_lock:
                    logger.info("Se omite %s: timelapse nocturno activo", night_id)
                    return 0
                image_candidates = []
                video_candidates = []
                try:
                    if config.METEOR_DETECTION_ENABLED and (force or not image_marker.exists()):
                        image_error_marker.unlink(missing_ok=True)
                        image_candidates, _image_output = detect_night(paths, force=force)
                        if image_marker.is_file():
                            image_error_marker.unlink(missing_ok=True)
                        else:
                            write_marker(image_error_marker, "detectar_meteoros.py", "error_missing_marker")
                except Exception:
                    logger.exception("Error en detector fotografico de meteoros para %s", night_id)
                    write_marker(image_error_marker, "detectar_meteoros.py", "error")
                try:
                    if config.METEOR_VIDEO_DETECTION_ENABLED and (force or not video_marker.exists()):
                        video_error_marker.unlink(missing_ok=True)
                        video_candidates, _video_output = detect_videos_night(paths, force=force)
                        if video_marker.is_file():
                            video_error_marker.unlink(missing_ok=True)
                        else:
                            write_marker(video_error_marker, "detectar_meteoros.py", "error_missing_marker")
                except Exception:
                    logger.exception("Error en detector de video de meteoros para %s", night_id)
                    write_marker(video_error_marker, "detectar_meteoros.py", "error")
    logger.info(
        "Detector de meteoros finalizado para %s: fotos=%s videos=%s salida=%s",
        night_id, len(image_candidates), len(video_candidates), output_dir,
    )
    # El informe NOCHE suele existir antes de que acaben estos detectores. Se
    # actualiza después, fuera de todos los locks, sin convertir el PDF en una
    # dependencia del detector ni afectar al resultado de la detección.
    try:
        from app.generar_productos_noche import SCOPE_NIGHT, generate

        report_result = generate(night_id, scope=SCOPE_NIGHT, force=True)
        if report_result:
            logger.warning(
                "No se pudo actualizar el informe tras los detectores para %s (codigo=%s)",
                night_id,
                report_result,
            )
    except Exception:
        logger.exception(
            "Los detectores terminaron, pero no se pudo actualizar el informe de %s",
            night_id,
        )
    return 0


def _required_markers(night_id: str) -> tuple[Path, ...]:
    paths = paths_for_night(night_id)
    output_dir = paths.meteor_candidates
    markers: list[Path] = []
    if config.METEOR_DETECTION_ENABLED:
        markers.append(output_dir / "deteccion_meteoros.ok")
    if config.METEOR_VIDEO_DETECTION_ENABLED:
        markers.append(output_dir / "videos" / "deteccion_videos_meteoros.ok")
    return tuple(markers)


def pending_night_detections() -> list[str]:
    """List closed nights whose enabled meteor detectors have not committed."""
    closed_through = last_closed_night()
    if not closed_through:
        return []
    return [
        night_id
        for night_id in list_nights()
        if night_id <= closed_through
        and paths_for_night(night_id).csv_path.is_file()
        and any(not marker.is_file() for marker in _required_markers(night_id))
    ]


def recover_pending_nights(max_nights: int | None = None) -> int:
    """Retry old detections so their complete Drive backup can later commit."""
    logger = get_logger("detector_meteoros", "meteor_detection.log")
    limit = (
        config.METEOR_DETECTION_RECOVERY_MAX_NIGHTS_PER_RUN
        if max_nights is None
        else max_nights
    )
    pending = pending_night_detections()
    selected = pending[:max(0, limit)]
    if not selected:
        logger.info("No hay detecciones de meteoros antiguas pendientes")
        return 0
    logger.info(
        "Recuperación de meteoros: pendientes=%s; siguiente=%s",
        len(pending),
        ", ".join(selected),
    )
    failed = False
    for night_id in selected:
        run(night_id)
        remaining = [marker for marker in _required_markers(night_id) if not marker.is_file()]
        if remaining:
            failed = True
            logger.warning(
                "Detección aún pendiente para %s; faltan marcadores: %s",
                night_id,
                ", ".join(str(marker) for marker in remaining),
            )
    return 1 if failed else 0


def main() -> int:
    args = parse_args()
    if args.recover_pending:
        return recover_pending_nights()
    if args.date:
        night_id = args.date
    elif args.last_closed_night:
        night_id = last_closed_night()
        if not night_id:
            get_logger("detector_meteoros", "meteor_detection.log").info(
                "No hay una noche cerrada disponible para el reintento vespertino"
            )
            return 0
    else:
        night_id = night_id_for_datetime()
    return run(night_id, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
