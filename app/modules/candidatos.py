"""Lectura conservadora del estado de los detectores diferidos."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from app import config
from app.modules.noches import NightPaths


PENDING = "PENDING"
COMPLETED = "COMPLETED"
ERROR = "ERROR"
DISABLED = "DISABLED"


def _count_csv_rows(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return sum(1 for _row in csv.DictReader(handle))
    except (OSError, csv.Error, UnicodeError):
        return None


def _json_count(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("candidate_count")
        return int(value) if value is not None else None
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _candidate_image(root: Path, value: object) -> Path | None:
    """Resolver una imagen declarada por el detector sin salir de su carpeta."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        resolved_root = root.resolve()
        resolved = (root / raw).resolve()
        if not resolved.is_relative_to(resolved_root):
            return None
    except (OSError, RuntimeError):
        return None
    if resolved.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        return None
    return resolved if resolved.is_file() else None


def _state(enabled: bool, marker: Path, error_marker: Path, _outputs: tuple[Path, ...]) -> str:
    """Resolver el estado solo mediante marcadores terminales.

    Los detectores pueden crear resultados parciales mientras siguen activos;
    su mera existencia no permite distinguir una ejecución en curso de un
    fallo. Los errores nuevos dejan un marcador explícito y, sin marcador
    terminal, el estado conservador es PENDIENTE.
    """
    if marker.is_file():
        return COMPLETED
    if error_marker.is_file():
        return ERROR
    return PENDING if enabled else DISABLED


def read_candidate_summary(paths: NightPaths) -> dict[str, object]:
    """Distinguir pendiente, completado, fallo y detector deshabilitado."""
    root = paths.meteor_candidates
    image_marker = root / "deteccion_meteoros.ok"
    image_error = root / "deteccion_meteoros.error"
    image_summary = root / "resumen_meteoros.json"
    image_csv = root / "candidatos_meteoros.csv"

    video_root = root / "videos"
    video_marker = video_root / "deteccion_videos_meteoros.ok"
    video_error = video_root / "deteccion_videos_meteoros.error"
    video_summary = video_root / "resumen_meteoros_video.json"
    video_csv = video_root / "candidatos_meteoros_video.csv"

    image_state = _state(
        config.METEOR_DETECTION_ENABLED,
        image_marker,
        image_error,
        (image_summary, image_csv),
    )
    video_state = _state(
        config.METEOR_VIDEO_DETECTION_ENABLED,
        video_marker,
        video_error,
        (video_summary, video_csv),
    )

    image_count = None
    candidate_images: list[dict[str, object]] = []
    if image_state == COMPLETED:
        image_count = _json_count(image_summary)
        if image_count is None:
            image_count = _count_csv_rows(image_csv)
        if image_count is None:
            image_state = ERROR
        else:
            try:
                with image_csv.open(newline="", encoding="utf-8-sig") as handle:
                    for row in csv.DictReader(handle):
                        image_path = _candidate_image(root, row.get("candidate_image"))
                        if image_path is not None:
                            candidate_images.append(
                                {
                                    "timestamp": row.get("timestamp", ""),
                                    "event_type": "photographic_candidate",
                                    "image_path": image_path,
                                }
                            )
            except (OSError, csv.Error, UnicodeError):
                pass

    transient_count: int | None = None
    slow_count: int | None = None
    video_count: int | None = None
    if video_state == COMPLETED:
        transient_count = 0
        slow_count = 0
        try:
            with video_csv.open(newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            transient_count = sum(
                str(row.get("event_type", "")).strip() == "transient_trace" for row in rows
            )
            slow_count = sum(
                str(row.get("event_type", "")).strip() == "slow_moving_point" for row in rows
            )
            video_count = len(rows)
            for row in rows:
                image_path = _candidate_image(video_root, row.get("debug_image"))
                if image_path is not None:
                    candidate_images.append(
                        {
                            "timestamp": row.get("timestamp", ""),
                            "event_type": row.get("event_type", ""),
                            "image_path": image_path,
                        }
                    )
        except (OSError, csv.Error, UnicodeError):
            video_count = _json_count(video_summary)
            if video_count == 0:
                transient_count = slow_count = 0
            else:
                transient_count = slow_count = None
            if video_count is None:
                video_state = ERROR

    completed_counts = [value for value in (image_count, video_count) if value is not None]
    total_known = sum(completed_counts)
    all_terminal = image_state in {COMPLETED, DISABLED} and video_state in {COMPLETED, DISABLED}
    total = total_known if all_terminal else None
    return {
        "image_state": image_state,
        "image_count": image_count,
        "video_state": video_state,
        "video_transient_trace_count": transient_count,
        "video_slow_moving_point_count": slow_count,
        "video_count": video_count,
        "total_count": total,
        "known_partial_count": total_known,
        "has_candidate_products": root.exists(),
        "candidate_images": sorted(
            candidate_images, key=lambda item: str(item.get("timestamp", ""))
        ),
    }
