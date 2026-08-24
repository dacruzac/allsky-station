"""Mapas horarios y nocturnos de frecuencia de nubosidad.

Cada píxel de la región científica se clasifica en todas las capturas NOCHE.
El producto representa el porcentaje de veces que el detector híbrido final
lo etiquetó como nube; no aplica márgenes de seguridad ni interpolación.
"""

from __future__ import annotations

import csv
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app import config
from app.modules.noches import night_window, paths_for_night, timezone

from . import calibration_support
from .brightness_map import BrightnessMapSettings, QUALITY_INVALID, QUALITY_VALID, _draw_region_boundaries, _region_masks
from .brightness_products import REGIONS, _atomic_upsert_csv
from .product_coherence import remove_manifest, validate_manifest, write_manifest


HOURLY_FIELDS = (
    ["night_id", "window_start", "window_end", "number_of_images_used", "first_capture_used", "last_capture_used"]
    + ["cloudiness_global_percent"]
    + [f"cloudiness_{long_name}_percent" for _short_name, long_name in REGIONS]
    + ["quality_flag_global"]
    + [f"quality_flag_{long_name}" for _short_name, long_name in REGIONS]
)

NIGHTLY_FIELDS = (
    [
        "night_id", "night_start", "night_end", "total_hourly_windows",
        "first_hourly_window", "last_hourly_window", "number_of_images_used", "first_capture_used", "last_capture_used",
        "cloudiness_night_global_percent", "quality_flag_night_global",
    ]
    + [
        field
        for _short_name, long_name in REGIONS
        for field in (
            f"cloudiness_night_{long_name}_percent",
            f"valid_hours_{long_name}",
            f"quality_flag_night_{long_name}",
        )
    ]
)


def products_dir(night_id: str) -> Path:
    return paths_for_night(night_id).products / config.CLOUD_FREQUENCY_PRODUCTS_FOLDER


def hourly_csv_path(night_id: str) -> Path:
    return products_dir(night_id) / f"nubosidad_horaria_{night_id}.csv"


def monthly_nightly_csv_path(night_id: str) -> Path:
    paths = paths_for_night(night_id)
    return paths.root.parent / f"nubosidad_nocturna_{paths.root.parent.name}.csv"


def nightly_map_path(night_id: str) -> Path:
    return products_dir(night_id) / f"nubosidad_nocturna_{night_id}.png"


def nightly_manifest_path(night_id: str) -> Path:
    return products_dir(night_id) / f"nubosidad_nocturna_{night_id}.product.json"


def _cache_root(night_id: str) -> Path:
    return config.CLOUD_FREQUENCY_CACHE_ROOT / "hourly_maps" / night_id


def _cloud_mask_candidates(night_id: str, image_name: str) -> tuple[Path, ...]:
    stem = Path(image_name).stem
    paths = paths_for_night(night_id)
    return (
        config.BRIGHTNESS_MAP_CACHE_ROOT / "cloud_masks" / night_id / f"{stem}_mask.png",
        paths.products / config.DEBUG_ROOT_FOLDER / config.DEBUG_CLOUDS_FOLDER / "masks" / f"{stem}_mask.png",
    )


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone())
    return parsed


def _load_mask_paths(night_id: str, window_start: datetime) -> tuple[list[tuple[datetime, Path]], list[str]]:
    """Seleccionar únicamente máscaras finales de la hora y modo NOCHE."""
    paths = paths_for_night(night_id)
    window_end = window_start + timedelta(minutes=config.BRIGHTNESS_MAP_WINDOW_MINUTES)
    selected: list[tuple[datetime, Path]] = []
    warnings: list[str] = []
    if not paths.csv_path.is_file():
        raise FileNotFoundError(f"No existe el CSV de la noche: {paths.csv_path}")
    with paths.csv_path.open("r", newline="", encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            if row.get("mode") != config.MODE_NIGHT:
                continue
            timestamp_text = row.get("timestamp", "")
            image_name = row.get("imagen", "")
            if not timestamp_text or not image_name:
                continue
            timestamp = _parse_timestamp(timestamp_text).astimezone(window_start.tzinfo)
            if not window_start <= timestamp < window_end:
                continue
            mask_path = next((candidate for candidate in _cloud_mask_candidates(night_id, image_name) if candidate.is_file()), None)
            if mask_path is None:
                warnings.append(f"{image_name}: máscara final ausente")
            else:
                selected.append((timestamp, mask_path))
    return sorted(selected, key=lambda item: item[0]), warnings


def _geometry() -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, np.ndarray]]:
    settings = BrightnessMapSettings()
    geometry, _geometry_path = calibration_support._load_geometry()
    scientific_u8 = calibration_support._create_scientific_mask(geometry)
    scientific = scientific_u8 > 0
    weights = calibration_support._create_sky_area_weights(geometry, scientific_u8)
    azimuth_deg, altitude_deg = calibration_support.pixel_to_horizontal_grid(geometry, settings.process_size)
    return scientific, weights, scientific_u8, _region_masks(azimuth_deg, altitude_deg, scientific)


def _weighted_cloudiness(values: np.ndarray, region: np.ndarray, weights: np.ndarray) -> float:
    area = float(weights[region].sum())
    return float(np.sum(values[region] * weights[region]) / area) if area > 0.0 else math.nan


def _round_or_nan(value: float) -> float:
    return round(value, 2) if math.isfinite(value) else math.nan


def _save_map(output_path: Path, values: np.ndarray, scientific: np.ndarray, regions: dict[str, np.ndarray]) -> None:
    """Guardar una escala fija: negro despejado, blanco nuboso (0--100 %)."""
    gray = np.clip(np.nan_to_num(values, nan=0.0) * 255.0 / 100.0, 0, 255).astype(np.uint8)
    image = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    image[~scientific] = 0
    image = _draw_region_boundaries(image, regions)
    height, width = image.shape[:2]
    legend_width = 250
    canvas = np.zeros((height, width + legend_width, 3), dtype=np.uint8)
    canvas[:, :width] = image
    bar_height, bar_width = min(600, height - 160), 34
    bar_x, bar_y = width + 55, (height - bar_height) // 2
    gradient = np.linspace(255, 0, bar_height, dtype=np.uint8).reshape(bar_height, 1)
    canvas[bar_y:bar_y + bar_height, bar_x:bar_x + bar_width] = cv2.cvtColor(
        np.repeat(gradient, bar_width, axis=1), cv2.COLOR_GRAY2BGR
    )
    cv2.rectangle(canvas, (bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height), (230, 230, 230), 1)
    for text, y in (("Frecuencia nubosa", bar_y - 46), ("porcentaje de imagenes", bar_y - 22)):
        cv2.putText(canvas, text, (width + 18, y), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(canvas, "100 %", (bar_x + 48, bar_y + 12), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(canvas, "0 %", (bar_x + 48, bar_y + bar_height), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(canvas, "negro: despejado", (width + 18, bar_y + bar_height + 42), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(canvas, "blanco: nuboso", (width + 18, bar_y + bar_height + 66), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output_path), canvas)


def _write_hourly(night_id: str, result: dict[str, Any]) -> Path:
    flag = result["quality_flag_global"]
    row: dict[str, Any] = {
        "night_id": night_id,
        "window_start": result["window_start"],
        "window_end": result["window_end"],
        "number_of_images_used": result["number_of_images_used"],
        "first_capture_used": result.get("first_capture_used", ""),
        "last_capture_used": result.get("last_capture_used", ""),
        "cloudiness_global_percent": _round_or_nan(result["cloudiness_global_percent"]) if flag == QUALITY_VALID else math.nan,
        "quality_flag_global": flag,
    }
    for short_name, long_name in REGIONS:
        region_flag = result[f"quality_flag_{short_name}"]
        row[f"cloudiness_{long_name}_percent"] = _round_or_nan(result[f"cloudiness_{short_name}_percent"]) if region_flag == QUALITY_VALID else math.nan
        row[f"quality_flag_{long_name}"] = region_flag
    path = hourly_csv_path(night_id)
    _atomic_upsert_csv(path, HOURLY_FIELDS, "window_start", row)
    return path


def process_hourly_cloud_frequency(night_id: str, window_start: datetime, logger: Any | None = None) -> dict[str, Any]:
    """Acumular la clasificación nuboso/despejado de una hora cerrada."""
    scientific, weights, _scientific_u8, regions = _geometry()
    masks, warnings = _load_mask_paths(night_id, window_start)
    cloudy_counts = np.zeros(scientific.shape, dtype=np.uint16)
    used = 0
    used_timestamps: list[datetime] = []
    for timestamp, path in masks:
        mask = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if mask is None:
            warnings.append(f"{path.name}: no se pudo leer")
            continue
        if mask.shape != scientific.shape:
            mask = cv2.resize(mask, (scientific.shape[1], scientific.shape[0]), interpolation=cv2.INTER_NEAREST)
        cloudy_counts += ((mask > 0) & scientific).astype(np.uint16)
        used += 1
        used_timestamps.append(timestamp)
    result: dict[str, Any] = {
        "window_start": window_start.isoformat(),
        "window_end": (window_start + timedelta(minutes=config.BRIGHTNESS_MAP_WINDOW_MINUTES)).isoformat(),
        "number_of_images_used": used,
        "first_capture_used": used_timestamps[0].isoformat() if used_timestamps else "",
        "last_capture_used": used_timestamps[-1].isoformat() if used_timestamps else "",
        "processing_warnings": " | ".join(warnings),
    }
    if used == 0:
        result["cloudiness_global_percent"] = math.nan
        result["quality_flag_global"] = QUALITY_INVALID
        for short_name, _long_name in REGIONS:
            result[f"cloudiness_{short_name}_percent"] = math.nan
            result[f"quality_flag_{short_name}"] = QUALITY_INVALID
    else:
        values = cloudy_counts.astype(np.float32) * (100.0 / used)
        result["cloudiness_global_percent"] = _weighted_cloudiness(values, scientific, weights)
        result["quality_flag_global"] = QUALITY_VALID
        for short_name, _long_name in REGIONS:
            result[f"cloudiness_{short_name}_percent"] = _weighted_cloudiness(values, regions[short_name], weights)
            result[f"quality_flag_{short_name}"] = QUALITY_VALID
        cache_path = _cache_root(night_id) / f"cloudiness_{window_start:%Y%m%d_%H00}.npz"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(cache_path, cloudy_counts=cloudy_counts, number_of_images=np.asarray(used, dtype=np.uint16))
        _save_map(products_dir(night_id) / f"nubosidad_horaria_{window_start:%Y%m%d_%H00}.png", values, scientific, regions)
    output = _write_hourly(night_id, result)
    if logger is not None:
        logger.info("Nubosidad horaria guardada: %s (%s máscaras)", output, used)
        if warnings:
            logger.warning("Nubosidad %s: %s", window_start.isoformat(), " | ".join(warnings[:4]))
    return result


def _read_hourly(night_id: str) -> list[dict[str, str]]:
    path = hourly_csv_path(night_id)
    if not path.is_file():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as source:
        return [row for row in csv.DictReader(source) if row.get("night_id") == night_id]


def read_nightly_cloud_frequency_summary(night_id: str) -> dict[str, str] | None:
    path = monthly_nightly_csv_path(night_id)
    if path.is_file():
        with path.open("r", newline="", encoding="utf-8-sig") as source:
            existing = next(
                (dict(row) for row in csv.DictReader(source) if row.get("night_id") == night_id),
                None,
            )
            if existing is not None:
                return existing
    # Respaldo histórico puro: usa el CSV horario sin escribir el resumen
    # mensual ni volver a procesar las máscaras originales.
    return _build_nightly_summary_row(night_id) if _read_hourly(night_id) else None


def _load_nightly_counts(night_id: str, shape: tuple[int, int]) -> tuple[np.ndarray, int]:
    """Sumar contadores horarios; cada captura conserva exactamente su peso."""
    total_counts = np.zeros(shape, dtype=np.uint32)
    total_images = 0
    for path in sorted(_cache_root(night_id).glob("cloudiness_*.npz")):
        with np.load(path) as payload:
            total_counts += payload["cloudy_counts"].astype(np.uint32)
            total_images += int(payload["number_of_images"])
    return total_counts, total_images


def _weighted_hourly_value(rows: list[dict[str, str]], field: str, flag_field: str) -> float:
    """Respaldo para regenerar desde CSV sin dar igual peso a cada hora."""
    numerator = 0.0
    denominator = 0
    for source in rows:
        if source.get(flag_field) != QUALITY_VALID:
            continue
        try:
            value = float(source.get(field, "nan"))
            images = int(source.get("number_of_images_used") or 0)
        except ValueError:
            continue
        if math.isfinite(value) and images > 0:
            numerator += value * images
            denominator += images
    return numerator / denominator if denominator else math.nan


def _build_nightly_summary_row(night_id: str) -> dict[str, Any]:
    """Construir en memoria el resumen con el algoritmo nocturno existente."""
    rows = _read_hourly(night_id)
    starts = sorted(row["window_start"] for row in rows if row.get("window_start"))
    captures = [row.get("first_capture_used", "") for row in rows if row.get("first_capture_used")]
    last_captures = [row.get("last_capture_used", "") for row in rows if row.get("last_capture_used")]
    night_start, night_end = night_window(night_id)
    scientific, weights, _scientific_u8, regions = _geometry()
    total_counts, total_images = _load_nightly_counts(night_id, scientific.shape)
    row: dict[str, Any] = {
        "night_id": night_id, "night_start": night_start.isoformat(), "night_end": night_end.isoformat(),
        "total_hourly_windows": len(rows), "first_hourly_window": starts[0] if starts else "",
        "last_hourly_window": starts[-1] if starts else "", "number_of_images_used": total_images or sum(int(source.get("number_of_images_used") or 0) for source in rows),
        "first_capture_used": min(captures) if captures else "", "last_capture_used": max(last_captures) if last_captures else "",
    }
    values = total_counts.astype(np.float32) * (100.0 / total_images) if total_images else None
    for short_name, long_name in REGIONS:
        if values is not None:
            value = _weighted_cloudiness(values, regions[short_name], weights)
        else:
            value = _weighted_hourly_value(rows, f"cloudiness_{long_name}_percent", f"quality_flag_{long_name}")
        valid_hours = sum(1 for source in rows if source.get(f"quality_flag_{long_name}") == QUALITY_VALID)
        row[f"cloudiness_night_{long_name}_percent"] = _round_or_nan(value)
        row[f"valid_hours_{long_name}"] = valid_hours
        row[f"quality_flag_night_{long_name}"] = QUALITY_VALID if math.isfinite(value) else QUALITY_INVALID
    if values is not None:
        global_value = _weighted_cloudiness(values, scientific, weights)
    else:
        global_value = _weighted_hourly_value(rows, "cloudiness_global_percent", "quality_flag_global")
    row["cloudiness_night_global_percent"] = _round_or_nan(global_value)
    row["quality_flag_night_global"] = QUALITY_VALID if math.isfinite(global_value) else QUALITY_INVALID
    return row


def update_nightly_cloud_frequency_summary(night_id: str) -> Path:
    row = _build_nightly_summary_row(night_id)
    path = monthly_nightly_csv_path(night_id)
    _atomic_upsert_csv(path, NIGHTLY_FIELDS, "night_id", row)
    return path


def create_nightly_cloud_frequency_map(night_id: str) -> tuple[Path, int]:
    scientific, _weights, _scientific_u8, regions = _geometry()
    total_counts, total_images = _load_nightly_counts(night_id, scientific.shape)
    output = nightly_map_path(night_id)
    if total_images:
        values = total_counts.astype(np.float32) * (100.0 / total_images)
        _save_map(output, values, scientific, regions)
    return output, total_images


def coherent_nightly_cloud_frequency_map(
    night_id: str,
    summary: dict[str, str] | None,
    map_path: Path | None,
) -> tuple[Path | None, str]:
    """Aceptar el mapa solo si coincide con resumen y CSV horario."""
    if (summary or {}).get("quality_flag_night_global") != QUALITY_VALID:
        return None, "resumen global inválido"
    valid, reason = validate_manifest(
        nightly_manifest_path(night_id),
        product="cloud_frequency",
        night_id=night_id,
        hourly_csv=hourly_csv_path(night_id),
        summary=summary,
        map_path=map_path,
    )
    return (map_path, reason) if valid else (None, reason)


def finalize_nightly_cloud_frequency(
    night_id: str, logger: Any | None = None
) -> tuple[Path, Path | None]:
    """Consolidar CSV y mapa sin volver a procesar imágenes originales."""
    summary = update_nightly_cloud_frequency_summary(night_id)
    manifest_path = nightly_manifest_path(night_id)
    remove_manifest(manifest_path)
    map_path, image_count = create_nightly_cloud_frequency_map(night_id)
    summary_row = read_nightly_cloud_frequency_summary(night_id)
    if (
        image_count > 0
        and summary_row is not None
        and summary_row.get("quality_flag_night_global") == QUALITY_VALID
        and hourly_csv_path(night_id).is_file()
        and map_path.is_file()
    ):
        write_manifest(
            manifest_path,
            product="cloud_frequency",
            night_id=night_id,
            hourly_csv=hourly_csv_path(night_id),
            summary=summary_row,
            map_path=map_path,
        )
    coherent_map, coherence_reason = coherent_nightly_cloud_frequency_map(
        night_id, summary_row, map_path
    )
    if logger is not None:
        logger.info(
            "Nubosidad nocturna finalizada: %s; mapa: %s "
            "(%s máscaras; coherencia: %s)",
            summary, coherent_map, image_count, coherence_reason,
        )
    return summary, coherent_map
