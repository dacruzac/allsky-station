#!/usr/bin/env python3
"""Añade geometría angular a candidatos de vídeo ya detectados, sin redetectar."""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import sys
from dataclasses import MISSING, asdict, fields
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from estacion_allsky.meteor_video_detection import (
    TRAJECTORY_FIELDS,
    VideoCandidate,
    _candidate_in_processed_geometry,
    _populate_trajectory_metrics,
    _video_diagnostic_metadata,
    _video_properties,
    _write_trajectory_product,
)


INT_FIELDS = {
    "frame_index",
    "detection_x1",
    "detection_y1",
    "detection_x2",
    "detection_y2",
    "threshold",
    "processed_width",
    "processed_height",
    "source_exposure_us",
}
BOOL_FIELDS = {
    "trajectory_direction_known",
    "trajectory_absolute_azimuth_calibrated",
    "apparent_angular_speed_is_lower_bound",
}


def _load_scientific_geometry(requested_path: Path | None):
    candidates: list[Path] = []
    if requested_path is not None:
        candidates.append(requested_path)
    candidates.append(config.ACTIVE_CALIBRATION_DIR / "pixel_geometry.py")
    for parent in Path(__file__).resolve().parents:
        candidates.extend(
            (
                parent / folder / "3_Resultados" / "geometria" / "pixel_geometry.py"
                for folder in ("Calibración", "Calibracion")
            )
        )
    geometry_path = next((path for path in candidates if path.is_file()), None)
    if geometry_path is None:
        return None, None
    spec = importlib.util.spec_from_file_location(
        "meteor_video_scientific_geometry", geometry_path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No se pudo cargar la geometria: {geometry_path}")
    geometry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(geometry)
    required = (
        "CX",
        "CY",
        "FISHEYE_RADIUS_PX",
        "pixel_to_horizontal",
    )
    missing = [name for name in required if not hasattr(geometry, name)]
    if missing:
        raise RuntimeError(
            f"Geometria incompleta ({geometry_path}): faltan {', '.join(missing)}"
        )
    return geometry, geometry_path


def _bool(value: object) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "si", "sí"}


def _candidate_from_row(row: dict[str, str]) -> VideoCandidate:
    required = [
        field.name
        for field in fields(VideoCandidate)
        if field.default is MISSING and field.default_factory is MISSING
    ]
    values: dict[str, object] = {}
    for name in required:
        raw = row.get(name, "")
        if name in INT_FIELDS:
            values[name] = int(float(raw or 0))
        elif name in {
            "source_video",
            "candidate_video",
            "timestamp",
            "event_type",
            "debug_image",
        }:
            values[name] = raw
        else:
            values[name] = float(raw or 0.0)
    candidate = VideoCandidate(**values)
    for field in fields(VideoCandidate):
        name = field.name
        if name in required or name not in row or row[name] == "":
            continue
        raw = row[name]
        if name in INT_FIELDS:
            value: object = int(float(raw))
        elif name in BOOL_FIELDS:
            value = _bool(raw)
        elif isinstance(getattr(candidate, name), float):
            value = float(raw)
        else:
            value = raw
        setattr(candidate, name, value)
    return candidate


def _raw_video(night_root: Path, name: str) -> Path | None:
    for folder in (
        config.METEOR_VIDEO_OPERATION_ROOT_NAME,
        *config.METEOR_VIDEO_LEGACY_ROOT_NAMES,
    ):
        path = night_root / folder / name
        if path.is_file():
            return path
    return None


def _atomic_csv(path: Path, fieldnames, rows) -> None:
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def enrich_csv(csv_path: Path, scientific_geometry=None) -> tuple[int, int]:
    output_dir = csv_path.parent
    candidate_root = output_dir.parent
    night_root = candidate_root.parent
    if night_root.name == "productos":
        night_root = night_root.parent
    with csv_path.open(newline="", encoding="utf-8") as handle:
        source_rows = list(csv.DictReader(handle))
    candidates: list[VideoCandidate] = []
    images_created = 0
    for row in source_rows:
        candidate = _candidate_from_row(row)
        raw_path = _raw_video(night_root, candidate.source_video)
        candidate_path = output_dir / candidate.candidate_video
        properties_path = raw_path or candidate_path
        if not properties_path.is_file():
            candidates.append(candidate)
            continue
        fps, measured_width, measured_height, _duration = _video_properties(
            properties_path
        )
        raw_width = (
            measured_width if raw_path is not None else config.METEOR_VIDEO_WIDTH
        )
        raw_height = (
            measured_height if raw_path is not None else config.METEOR_VIDEO_HEIGHT
        )
        diagnostic = _video_diagnostic_metadata(night_root, candidate.source_video)
        _populate_trajectory_metrics(
            candidate,
            raw_width,
            raw_height,
            fps,
            max(1, config.METEOR_VIDEO_DETECTION_FRAME_STRIDE),
            scientific_geometry=scientific_geometry,
            exposure_us=diagnostic.get("exposure_us"),
            gain=diagnostic.get("gain"),
            source_start_timestamp=diagnostic.get("segment_start"),
        )
        display_candidate = candidate
        display_path = raw_path or candidate_path
        if candidate.processing_status == "processed" and candidate_path.is_file():
            display_candidate = _candidate_in_processed_geometry(
                candidate, raw_width, raw_height
            )
            display_path = candidate_path
        trajectory_path = _write_trajectory_product(
            display_path, display_candidate, output_dir / "trayectorias"
        )
        if trajectory_path is not None:
            candidate.trajectory_image = str(
                Path("trayectorias") / trajectory_path.name
            )
            images_created += 1
        candidates.append(candidate)

    _atomic_csv(
        csv_path,
        VideoCandidate.__annotations__.keys(),
        (asdict(candidate) for candidate in candidates),
    )
    _atomic_csv(
        output_dir / "trayectorias_meteoros_video.csv",
        TRAJECTORY_FIELDS,
        (
            {field: getattr(candidate, field) for field in TRAJECTORY_FIELDS}
            for candidate in candidates
        ),
    )
    summary_path = output_dir / "resumen_meteoros_video.json"
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        summary = {}
    tracked = [
        item.apparent_angular_speed_deg_s
        for item in candidates
        if not item.apparent_angular_speed_is_lower_bound
    ]
    lower = [
        item.apparent_angular_speed_deg_s
        for item in candidates
        if item.apparent_angular_speed_is_lower_bound
    ]
    summary.pop("exact_angular_speed_count", None)
    summary.pop("median_exact_angular_speed_deg_s", None)
    summary.update(
        {
            "trajectory_products": True,
            "trajectory_candidate_count": len(candidates),
            "trajectory_model": (
                candidates[0].trajectory_model
                if candidates
                else "fisheye_equidistant_zenith_approximation_v1"
            ),
            "absolute_azimuth_calibrated": bool(candidates)
            and all(item.trajectory_absolute_azimuth_calibrated for item in candidates),
            "calibrated_trajectory_count": sum(
                item.trajectory_absolute_azimuth_calibrated for item in candidates
            ),
            "fallback_trajectory_count": sum(
                not item.trajectory_absolute_azimuth_calibrated for item in candidates
            ),
            "tracked_angular_speed_count": len(tracked),
            "lower_bound_angular_speed_count": len(lower),
            "median_tracked_angular_speed_deg_s": round(float(np.median(tracked)), 4)
            if tracked
            else None,
            "median_lower_bound_angular_speed_deg_s": round(float(np.median(lower)), 4)
            if lower
            else None,
        }
    )
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return len(candidates), images_created


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--observations-root",
        type=Path,
        default=config.OBSERVATIONS_ROOT,
        help="Raíz que contiene carpetas de noches.",
    )
    parser.add_argument(
        "--geometry-file",
        type=Path,
        help=(
            "pixel_geometry.py cientifico. Si se omite, usa la calibracion "
            "activa o la localiza en Calibracion/3_Resultados."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    scientific_geometry, geometry_path = _load_scientific_geometry(args.geometry_file)
    if scientific_geometry is None:
        print(
            "AVISO: no se encontro pixel_geometry.py; se usara la "
            "aproximacion equidistante sin azimut absoluto."
        )
    else:
        print(f"Geometria cientifica: {geometry_path}")
    csv_paths = sorted(args.observations_root.rglob("candidatos_meteoros_video.csv"))
    total_candidates = 0
    total_images = 0
    for csv_path in csv_paths:
        candidates, images = enrich_csv(csv_path, scientific_geometry)
        total_candidates += candidates
        total_images += images
        print(f"{csv_path}: candidatos={candidates} trayectorias={images}")
    print(
        f"FINALIZADO: noches={len(csv_paths)} candidatos={total_candidates} "
        f"imagenes_trayectoria={total_images}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
