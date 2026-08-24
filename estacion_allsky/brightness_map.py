"""Mapas horarios de brillo instrumental relativo del cielo nocturno.

Este módulo no calibra fotométricamente la cámara. Compone, mediante la
mediana temporal, los píxeles despejados de varias capturas ya procesadas por
el detector híbrido de nubes.
"""

from __future__ import annotations

import csv
import logging
import math
import os
import time
import warnings
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

import cv2
import numpy as np

from app import config
from . import calibration_support
from .astronomy import get_moon_context


QUALITY_VALID = "VALID"
QUALITY_INVALID = "INVALID"


@dataclass(frozen=True)
class BrightnessMapSettings:
    """Parámetros operativos de la composición temporal."""

    process_size: int = config.CLOUD_COVER_PROCESS_SIZE
    min_altitude_deg: float = config.CLOUD_COVER_MIN_ALTITUDE_DEG
    cloud_safety_margin_px: int = config.CLOUD_SAFETY_MARGIN_PX
    min_valid_samples_per_pixel: int = config.MIN_VALID_SAMPLES_PER_PIXEL
    max_interpolable_hole_pixels: int = config.MAX_INTERPOLABLE_HOLE_PIXELS
    moon_exclusion_radius_deg: float = config.MOON_EXCLUSION_RADIUS_DEG
    min_global_valid_area_fraction: float = config.MIN_GLOBAL_VALID_AREA_FRACTION
    min_regional_valid_area_fraction: float = config.MIN_REGIONAL_VALID_AREA_FRACTION
    block_rows: int = config.BRIGHTNESS_MAP_MEDIAN_BLOCK_ROWS
    smoothing_sigma_px: float = config.BRIGHTNESS_MAP_SMOOTHING_SIGMA_PX


@dataclass(frozen=True)
class Sample:
    """Una captura nocturna apta para la ventana seleccionada."""

    timestamp: datetime
    image_path: Path
    mask_path: Path
    exposure: str
    gain: str
    mode: str


def _parse_timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        result = result.replace(tzinfo=ZoneInfo(config.TIMEZONE))
    return result.astimezone(ZoneInfo(config.TIMEZONE))


def _normalise_setting(value: object) -> str:
    """Normalizar valores CSV para comparar configuraciones instrumentales."""
    if value is None:
        return ""
    text = str(value).strip()
    try:
        return f"{float(text):.9g}"
    except ValueError:
        return text.lower()


def load_window_samples(
    night_root: Path,
    window_start: datetime,
    duration_minutes: int,
    cloud_masks_dir: Path | None = None,
) -> tuple[list[Sample], list[str]]:
    """Seleccionar capturas NOCHE y sus máscaras finales ya guardadas."""
    night_id = night_root.name
    csv_path = night_root / "datos" / f"datos_{night_id}.csv"
    if not csv_path.is_file():
        raise FileNotFoundError(f"No existe el CSV de la noche: {csv_path}")

    window_end = window_start + timedelta(minutes=duration_minutes)
    images_dir = night_root / "imagenes"
    mask_dirs = []
    if cloud_masks_dir is not None:
        mask_dirs.append(cloud_masks_dir)
    mask_dirs.append(
        night_root / "productos" / config.DEBUG_ROOT_FOLDER / config.DEBUG_CLOUDS_FOLDER / "masks"
    )
    # Compatibilidad con las primeras pruebas, que guardaban esta cache dentro
    # de productos. Las capturas nuevas se leen antes desde runtime/cache.
    mask_dirs.append(night_root / "productos" / "brillo_nocturno" / "cloud_masks")
    warnings: list[str] = []
    samples: list[Sample] = []
    with csv_path.open("r", newline="", encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            if row.get("mode") != config.MODE_NIGHT:
                continue
            timestamp_text = row.get("timestamp", "")
            if not timestamp_text:
                continue
            timestamp = _parse_timestamp(timestamp_text)
            if not window_start <= timestamp < window_end:
                continue
            image_name = row.get("imagen", "")
            if not image_name:
                warnings.append(f"{timestamp.isoformat()}: sin nombre de imagen en CSV")
                continue
            image_path = images_dir / image_name
            mask_filename = f"{Path(image_name).stem}_mask.png"
            mask_path = next(
                (directory / mask_filename for directory in mask_dirs if (directory / mask_filename).is_file()),
                None,
            )
            if not image_path.is_file():
                warnings.append(f"{image_name}: imagen ausente")
                continue
            if mask_path is None:
                warnings.append(f"{image_name}: máscara final de nubes ausente")
                continue
            samples.append(
                Sample(
                    timestamp=timestamp,
                    image_path=image_path,
                    mask_path=mask_path,
                    exposure=_normalise_setting(row.get("shutter_s")),
                    gain=_normalise_setting(row.get("gain")),
                    mode=row.get("mode", ""),
                )
            )
    return samples, warnings


def _instrument_signature(sample: Sample) -> tuple[str, str, str]:
    return sample.mode, sample.exposure, sample.gain


def _validate_samples(samples: Iterable[Sample]) -> tuple[str, str]:
    signatures = {_instrument_signature(sample) for sample in samples}
    if len(signatures) != 1:
        raise ValueError(
            "La ventana contiene configuraciones instrumentales incompatibles "
            f"({sorted(signatures)}); no se mezclarán."
        )
    mode, exposure, gain = signatures.pop()
    if mode != config.MODE_NIGHT or not exposure or not gain or exposure == "auto" or gain == "auto":
        raise ValueError("Las capturas no tienen una configuración nocturna fija compatible")
    return exposure, gain


def _dilate_cloud_mask(cloud_mask: np.ndarray, margin_px: int) -> np.ndarray:
    if margin_px < 0:
        raise ValueError("El margen de nubes no puede ser negativo")
    if margin_px == 0:
        return cloud_mask > 0
    diameter = 2 * int(margin_px) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (diameter, diameter))
    return cv2.dilate(cloud_mask, kernel) > 0


def _moon_exclusion_mask(
    azimuth_deg: np.ndarray,
    altitude_deg: np.ndarray,
    moon: dict,
    radius_deg: float,
) -> np.ndarray:
    """Máscara angular alrededor de la Luna para una captura concreta."""
    moon_altitude = moon.get("altitude_deg")
    moon_azimuth = moon.get("azimuth_deg")
    if moon_altitude is None or moon_azimuth is None or moon_altitude <= 0:
        return np.zeros(azimuth_deg.shape, dtype=bool)
    altitude_rad = np.radians(altitude_deg)
    moon_altitude_rad = math.radians(float(moon_altitude))
    cosine = (
        np.sin(altitude_rad) * math.sin(moon_altitude_rad)
        + np.cos(altitude_rad)
        * math.cos(moon_altitude_rad)
        * np.cos(np.radians(azimuth_deg - float(moon_azimuth)))
    )
    separation_deg = np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0)))
    return separation_deg <= radius_deg


def _region_masks(azimuth_deg: np.ndarray, altitude_deg: np.ndarray, scientific: np.ndarray) -> dict[str, np.ndarray]:
    """Dividir la bóveda en ocho sectores bajos y un cénit independiente."""
    lower_sky = scientific & (altitude_deg <= 60.0)
    return {
        "n": ((azimuth_deg >= 337.5) | (azimuth_deg < 22.5)) & lower_sky,
        "ne": (azimuth_deg >= 22.5) & (azimuth_deg < 67.5) & lower_sky,
        "e": (azimuth_deg >= 67.5) & (azimuth_deg < 112.5) & lower_sky,
        "se": (azimuth_deg >= 112.5) & (azimuth_deg < 157.5) & lower_sky,
        "s": (azimuth_deg >= 157.5) & (azimuth_deg < 202.5) & lower_sky,
        "sw": (azimuth_deg >= 202.5) & (azimuth_deg < 247.5) & lower_sky,
        "w": (azimuth_deg >= 247.5) & (azimuth_deg < 292.5) & lower_sky,
        "nw": (azimuth_deg >= 292.5) & (azimuth_deg < 337.5) & lower_sky,
        "zenith": (altitude_deg > 60.0) & scientific,
    }


OUTER_REGION_ORDER: tuple[str, ...] = ("n", "ne", "e", "se", "s", "sw", "w", "nw")


def _interpolate_missing_outer_sector_indices(
    indices: dict[str, tuple[float, float, str]],
) -> tuple[dict[str, tuple[float, float, str]], tuple[str, ...]]:
    """Interpolar un único sector exterior entre sus dos vecinos medidos.

    Los ocho sectores bajos están separados uniformemente 45 grados: la
    interpolación lineal en el azimut es por tanto la media de ambos vecinos.
    Se evalúa sobre el estado original para no encadenar valores interpolados.
    El cénit nunca participa en esta operación.
    """
    original = dict(indices)
    result = dict(indices)
    interpolated: list[str] = []
    for position, name in enumerate(OUTER_REGION_ORDER):
        value, fraction, flag = original[name]
        if flag == QUALITY_VALID or math.isfinite(value):
            continue
        previous_name = OUTER_REGION_ORDER[(position - 1) % len(OUTER_REGION_ORDER)]
        next_name = OUTER_REGION_ORDER[(position + 1) % len(OUTER_REGION_ORDER)]
        previous_value, _previous_fraction, previous_flag = original[previous_name]
        next_value, _next_fraction, next_flag = original[next_name]
        if (
            previous_flag == QUALITY_VALID
            and next_flag == QUALITY_VALID
            and math.isfinite(previous_value)
            and math.isfinite(next_value)
        ):
            result[name] = (0.5 * (previous_value + next_value), fraction, QUALITY_VALID)
            interpolated.append(name)
    return result, tuple(interpolated)


def calculate_region_solid_angles(settings: BrightnessMapSettings | None = None) -> dict[str, float]:
    """Devolver el Ã¡rea angular real de las nueve regiones de brillo.

    Es la misma geometrÃ­a, mÃ¡scara cientÃ­fica y ponderaciÃ³n por Ã¡ngulo
    sÃ³lido que usa :func:`process_brightness_window`.  El resumen nocturno
    la reutiliza para no convertir los sectores en una media simple.
    """
    settings = settings or BrightnessMapSettings()
    geometry, _geometry_path = calibration_support._load_geometry()
    scientific_u8 = calibration_support._create_scientific_mask(geometry)
    scientific = scientific_u8 > 0
    weights = calibration_support._create_sky_area_weights(geometry, scientific_u8)
    azimuth_deg, altitude_deg = calibration_support.pixel_to_horizontal_grid(
        geometry, settings.process_size
    )
    regions = _region_masks(azimuth_deg, altitude_deg, scientific)
    return {name: float(weights[mask].sum()) for name, mask in regions.items()}


def _calculate_median_maps(
    intensities: np.ndarray,
    valid_stack: np.ndarray,
    min_valid_samples: int,
    block_rows: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Calcular mediana y MAD por bloques para contener el pico de memoria."""
    _samples, height, width = intensities.shape
    measured = np.full((height, width), np.nan, dtype=np.float32)
    dispersion = np.full((height, width), np.nan, dtype=np.float32)
    counts = valid_stack.sum(axis=0, dtype=np.uint16)
    evaluated = counts >= min_valid_samples
    for start in range(0, height, block_rows):
        end = min(height, start + block_rows)
        block = intensities[:, start:end].astype(np.float32)
        block[~valid_stack[:, start:end]] = np.nan
        # Las zonas totalmente inválidas son esperables: se convierten después
        # en NaN y no deben llenar el registro con avisos de NumPy.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="All-NaN slice encountered", category=RuntimeWarning)
            median = np.nanmedian(block, axis=0).astype(np.float32)
            mad = np.nanmedian(np.abs(block - median[None, :, :]), axis=0).astype(np.float32)
        keep = evaluated[start:end]
        median[~keep] = np.nan
        mad[~keep] = np.nan
        measured[start:end] = median
        dispersion[start:end] = mad
    return measured, counts, dispersion, evaluated


def _interpolate_small_holes(measured: np.ndarray, scientific_mask: np.ndarray, maximum_pixels: int) -> np.ndarray:
    """Rellenar solo huecos aislados; el producto científico no se modifica."""
    interpolated = measured.copy()
    if maximum_pixels <= 0 or not np.isfinite(measured).any():
        return interpolated
    holes = (scientific_mask > 0) & ~np.isfinite(measured)
    components, labels, statistics, _centroids = cv2.connectedComponentsWithStats(holes.astype(np.uint8), 8)
    scientific_u8 = (scientific_mask > 0).astype(np.uint8)
    interior_u8 = cv2.erode(scientific_u8, np.ones((3, 3), dtype=np.uint8), iterations=1)
    scientific_boundary = (scientific_u8 > 0) & (interior_u8 == 0)
    allowed = np.zeros(holes.shape, dtype=np.uint8)
    for label in range(1, components):
        component = labels == label
        touches_scientific_boundary = bool(np.any(component & scientific_boundary))
        if (
            int(statistics[label, cv2.CC_STAT_AREA]) <= maximum_pixels
            and not touches_scientific_boundary
        ):
            allowed[component] = 255
    if not np.any(allowed):
        return interpolated
    finite = measured[np.isfinite(measured)]
    low, high = np.percentile(finite, (1.0, 99.0))
    if high <= low:
        high = low + 1.0
    display = np.nan_to_num((measured - low) * (255.0 / (high - low)), nan=0.0)
    filled = cv2.inpaint(np.clip(display, 0, 255).astype(np.uint8), allowed, 3, cv2.INPAINT_TELEA)
    interpolated[allowed > 0] = filled[allowed > 0].astype(np.float32) * (high - low) / 255.0 + low
    return interpolated


def _smooth_measured_map(measured: np.ndarray, sigma_px: float) -> np.ndarray:
    """Suavizar áreas medidas sin convertir huecos no evaluados en datos.

    Se aplica una convolución gaussiana normalizada por la máscara de datos.
    Así se reduce ruido de píxel sin usar la interpolación visual ni rellenar
    regiones cuya mediana temporal no existe.
    """
    if sigma_px <= 0.0:
        return measured.copy()
    valid = np.isfinite(measured)
    if not np.any(valid):
        return measured.copy()
    values = np.nan_to_num(measured, nan=0.0).astype(np.float32)
    support = valid.astype(np.float32)
    weighted = cv2.GaussianBlur(values * support, (0, 0), sigma_px)
    normalisation = cv2.GaussianBlur(support, (0, 0), sigma_px)
    smoothed = np.full(measured.shape, np.nan, dtype=np.float32)
    np.divide(weighted, normalisation, out=smoothed, where=normalisation > 1e-6)
    smoothed[~valid] = np.nan
    return smoothed


def _weighted_index(
    brightness: np.ndarray,
    evaluated: np.ndarray,
    region: np.ndarray,
    weights: np.ndarray,
    minimum_area_fraction: float,
) -> tuple[float, float, str]:
    available_weight = float(weights[region].sum())
    valid = evaluated & region
    valid_weight = float(weights[valid].sum())
    fraction = valid_weight / available_weight if available_weight else 0.0
    if fraction < minimum_area_fraction or valid_weight <= 0.0:
        return math.nan, fraction, QUALITY_INVALID
    value = float(np.sum(brightness[valid] * weights[valid]) / valid_weight)
    return value, fraction, QUALITY_VALID


def _display_map(
    values: np.ndarray,
    mask: np.ndarray | None = None,
    colormap: int = cv2.COLORMAP_TURBO,
    value_range: tuple[float, float] | None = None,
) -> np.ndarray:
    finite = values[np.isfinite(values)]
    result = np.zeros((*values.shape, 3), dtype=np.uint8)
    if finite.size == 0:
        return result
    low, high = value_range or tuple(np.percentile(finite, (2.0, 98.0)))
    if high <= low:
        high = low + 1.0
    normalised = np.clip((np.nan_to_num(values, nan=low) - low) * 255.0 / (high - low), 0, 255).astype(np.uint8)
    result = cv2.applyColorMap(normalised, colormap)
    if mask is not None:
        result[~mask] = 0
    return result


def _robust_display_range(values: np.ndarray) -> tuple[float, float] | None:
    """Devolver el rango robusto compartido con la representación en color."""
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    low, high = np.percentile(finite, (2.0, 98.0))
    if high <= low:
        high = low + 1.0
    return float(low), float(high)


def _add_color_legend(
    image: np.ndarray,
    title: str,
    value_range: tuple[float, float],
) -> np.ndarray:
    """Añadir una leyenda vertical de la escala instrumental relativa."""
    low, high = value_range
    height, width = image.shape[:2]
    legend_width = 250
    canvas = np.zeros((height, width + legend_width, 3), dtype=np.uint8)
    canvas[:, :width] = image
    bar_height = min(600, height - 160)
    bar_width = 34
    bar_x = width + 55
    bar_y = (height - bar_height) // 2
    gradient = np.linspace(255, 0, bar_height, dtype=np.uint8).reshape(bar_height, 1)
    colorbar = cv2.applyColorMap(np.repeat(gradient, bar_width, axis=1), cv2.COLORMAP_TURBO)
    canvas[bar_y:bar_y + bar_height, bar_x:bar_x + bar_width] = colorbar
    cv2.rectangle(canvas, (bar_x, bar_y), (bar_x + bar_width, bar_y + bar_height), (230, 230, 230), 1)
    # La leyenda nombra la magnitud y el tratamiento lunar, no el canal de
    # imagen empleado internamente.  Se aumenta algo la tipografía porque el
    # PNG también se incrusta reducido en el informe PDF.
    cv2.putText(canvas, "Intensidad relativa", (width + 18, bar_y - 48), cv2.FONT_HERSHEY_SIMPLEX, 0.70, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, title, (width + 18, bar_y - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.68, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, f"{high:.0f}", (bar_x + 48, bar_y + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.70, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, f"{low:.0f}", (bar_x + 48, bar_y + bar_height), cv2.FONT_HERSHEY_SIMPLEX, 0.70, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, "azul: menor", (width + 18, bar_y + bar_height + 46), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, "rojo: mayor", (width + 18, bar_y + bar_height + 74), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 255, 255), 2, cv2.LINE_AA)
    return canvas


def _label_panel(image: np.ndarray, text: str) -> np.ndarray:
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    panel = image.copy()
    cv2.rectangle(panel, (0, 0), (min(760, panel.shape[1]), 40), (0, 0, 0), -1)
    cv2.putText(panel, text, (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.68, (255, 255, 255), 1, cv2.LINE_AA)
    return panel


def _geometry_overlay(
    evaluated: np.ndarray,
    regions: dict[str, np.ndarray],
    moon_excluded: np.ndarray,
) -> np.ndarray:
    overlay = np.zeros((*evaluated.shape, 3), dtype=np.uint8)
    overlay[evaluated] = (30, 120, 30)
    overlay[moon_excluded] = (50, 50, 180)
    colors = {
        "n": (255, 150, 0), "ne": (255, 200, 0), "e": (0, 255, 255),
        "se": (0, 220, 180), "s": (0, 150, 255), "sw": (150, 80, 255),
        "w": (255, 255, 0), "nw": (255, 150, 180), "zenith": (255, 0, 255),
    }
    for name, mask in regions.items():
        contours, _hierarchy = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(overlay, contours, -1, colors[name], 1)
    return overlay


def _draw_region_boundaries(image: np.ndarray, regions: dict[str, np.ndarray]) -> np.ndarray:
    """Marcar los nueve sectores sin alterar la escala de color del mapa."""
    result = image.copy()
    for name, mask in regions.items():
        contours, _hierarchy = cv2.findContours(
            mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        cv2.drawContours(result, contours, -1, (245, 245, 245), 1, cv2.LINE_AA)
        moments = cv2.moments(mask.astype(np.uint8))
        if moments["m00"]:
            x = int(moments["m10"] / moments["m00"])
            y = int(moments["m01"] / moments["m00"])
            label = name.upper()
            (label_width, label_height), _baseline = cv2.getTextSize(
                label, cv2.FONT_HERSHEY_SIMPLEX, 0.85, 2
            )
            origin = (x - label_width // 2, y + label_height // 2)
            cv2.putText(result, label, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 0, 0), 4, cv2.LINE_AA)
            cv2.putText(result, label, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.85, (255, 255, 255), 2, cv2.LINE_AA)
    return result


def _save_brightness_png(
    output_path: Path,
    interpolated: np.ndarray,
    regions: dict[str, np.ndarray],
    title: str,
) -> None:
    fixed_range = _display_range()
    image = _display_map(interpolated, np.isfinite(interpolated), value_range=fixed_range)
    image = _draw_region_boundaries(image, regions)
    image = _add_color_legend(image, title, fixed_range)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output_path), image)


def _display_range() -> tuple[float, float]:
    """Rango fijo comun del unico producto con Luna excluida."""
    return config.BRIGHTNESS_MAP_DISPLAY_MIN, config.BRIGHTNESS_MAP_DISPLAY_MAX


def _save_png_products(
    hourly_map_path: Path,
    diagnostic_path: Path | None,
    measured: np.ndarray,
    interpolated: np.ndarray,
    counts: np.ndarray,
    dispersion: np.ndarray,
    evaluated: np.ndarray,
    regions: dict[str, np.ndarray],
    moon_excluded: np.ndarray,
) -> None:
    display_range = _display_range()
    measured_png = _display_map(measured, np.isfinite(measured), value_range=display_range)
    interpolated_png = _display_map(interpolated, np.isfinite(interpolated), value_range=display_range)
    counts_png = _display_map(counts.astype(np.float32), counts > 0, cv2.COLORMAP_VIRIDIS)
    _save_brightness_png(
        hourly_map_path, interpolated, regions, "Luna excluida",
    )
    if diagnostic_path is None:
        return
    measured_with_regions = _draw_region_boundaries(measured_png, regions)
    interpolated_with_regions = _draw_region_boundaries(interpolated_png, regions)
    diagnostic = cv2.vconcat([
        cv2.hconcat([
            _label_panel(measured_with_regions, "Brillo medido suavizado"),
            _label_panel(interpolated_with_regions, "Brillo con Luna excluida y sectores"),
        ]),
        cv2.hconcat([
            _label_panel(counts_png, "Numero de muestras validas"),
            _label_panel(_geometry_overlay(evaluated, regions, moon_excluded), "Cobertura y exclusion lunar"),
        ]),
    ])
    diagnostic_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(diagnostic_path), diagnostic)


def _save_sample_debug(
    debug_dir: Path,
    sample: Sample,
    image_small: np.ndarray,
    cloud_mask: np.ndarray,
    dilated_clouds: np.ndarray,
    scientific: np.ndarray,
    valid: np.ndarray,
    moon_excluded: np.ndarray,
) -> None:
    """Guardar los insumos de cada muestra para revisar la selección despejada.

    Las cuatro imágenes conservan la resolución de proceso de 1000 × 1000:
    foto reducida, máscara final, margen adicional y una comparativa coloreada.
    """
    debug_dir.mkdir(parents=True, exist_ok=True)
    stem = sample.image_path.stem
    cloud_pixels = (cloud_mask > 0) & scientific
    scientific_pixels = int(np.count_nonzero(scientific))
    cloud_fraction_percent = (
        100.0 * float(np.count_nonzero(cloud_pixels)) / scientific_pixels
        if scientific_pixels else 0.0
    )
    full_safety_mask = dilated_clouds & scientific
    safety_only = full_safety_mask & ~cloud_pixels
    overlay = image_small.copy()
    overlay[safety_only] = cv2.addWeighted(
        overlay, 0.50, np.full_like(overlay, (0, 255, 255)), 0.50, 0
    )[safety_only]
    overlay[cloud_pixels] = cv2.addWeighted(
        overlay, 0.45, np.full_like(overlay, (0, 0, 255)), 0.55, 0
    )[cloud_pixels]
    overlay[moon_excluded] = cv2.addWeighted(
        overlay, 0.55, np.full_like(overlay, (255, 0, 0)), 0.45, 0
    )[moon_excluded]
    comparison = cv2.hconcat([
        _label_panel(image_small, "Captura reducida usada (1000 px)"),
        _label_panel(
            overlay,
            f"Nubosidad: {cloud_fraction_percent:.1f}% | rojo=nube; amarillo=margen; azul=Luna",
        ),
    ])
    cv2.imwrite(
        str(debug_dir / f"captura_{stem}_overlay.jpg"),
        comparison,
        [cv2.IMWRITE_JPEG_QUALITY, 92],
    )


def _clear_generated_sample_debug(debug_dir: Path, window_prefix: str) -> None:
    """Eliminar solo diagnósticos regenerables de una misma ventana."""
    if not debug_dir.is_dir():
        return
    for path in debug_dir.iterdir():
        if path.is_file() and (
            path.name.startswith(f"captura_{window_prefix}")
            or path.name == f"brightness_diagnostic_{window_prefix}.png"
        ):
            path.unlink()


def _peak_memory_mib() -> float | None:
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / (1024.0 ** 2)
    except ImportError:
        return None


def process_brightness_window(
    night_root: Path,
    window_start: datetime,
    duration_minutes: int,
    output_root: Path,
    settings: BrightnessMapSettings | None = None,
    logger: logging.Logger | None = None,
    cloud_masks_dir: Path | None = None,
    debug_root: Path | None = None,
    cache_root: Path | None = None,
) -> dict:
    """Construir y guardar los productos de una ventana temporal histórica."""
    settings = settings or BrightnessMapSettings()
    logger = logger or logging.getLogger(__name__)
    if duration_minutes != config.BRIGHTNESS_MAP_WINDOW_MINUTES:
        raise ValueError(
            f"La duración de una ventana debe ser {config.BRIGHTNESS_MAP_WINDOW_MINUTES} minutos"
        )
    if window_start.minute != 0 or window_start.second != 0 or window_start.microsecond != 0:
        raise ValueError("Las ventanas de brillo deben empezar exactamente a una hora en punto")
    if settings.process_size != config.CLOUD_COVER_PROCESS_SIZE:
        raise ValueError("La prueba reutiliza la resolución de proceso del detector de nubes")
    if settings.min_altitude_deg != config.CLOUD_COVER_MIN_ALTITUDE_DEG:
        raise ValueError("La prueba debe usar la misma altura científica que las máscaras de nubes")
    started = time.perf_counter()
    samples, warnings = load_window_samples(
        night_root, window_start, duration_minutes, cloud_masks_dir=cloud_masks_dir
    )
    if not samples:
        raise ValueError("No se encontraron capturas nocturnas con máscara final en la ventana")
    window_end = window_start + timedelta(minutes=duration_minutes)
    stamp = window_start.strftime("%Y%m%d_%H%M%S")
    output_root.mkdir(parents=True, exist_ok=True)
    hourly_map_path = output_root / f"brillo_horario_{window_start:%Y%m%d_%H00}.png"
    debug_dir = output_root if debug_root is None else debug_root
    if config.BRIGHTNESS_MAP_DEBUG:
        debug_dir.mkdir(parents=True, exist_ok=True)
        _clear_generated_sample_debug(debug_dir, window_start.strftime("%Y%m%d_%H"))
    geometry, _geometry_path = calibration_support._load_geometry()
    scientific_u8 = calibration_support._create_scientific_mask(geometry)
    scientific = scientific_u8 > 0
    weights = calibration_support._create_sky_area_weights(geometry, scientific_u8)
    azimuth_deg, altitude_deg = calibration_support.pixel_to_horizontal_grid(geometry, settings.process_size)
    regions = _region_masks(azimuth_deg, altitude_deg, scientific)
    science_area = float(weights[scientific].sum())
    eligible_samples: list[Sample] = []
    for sample in samples:
        cloud_mask = cv2.imread(str(sample.mask_path), cv2.IMREAD_GRAYSCALE)
        if cloud_mask is None or cloud_mask.shape != scientific.shape:
            warnings.append(f"{sample.image_path.name}: mascara final invalida")
            continue
        cloud_fraction = float(np.count_nonzero((cloud_mask > 0) & scientific) / np.count_nonzero(scientific))
        if cloud_fraction > config.BRIGHTNESS_MAP_MAX_CLOUD_FRACTION_PER_IMAGE:
            warnings.append(
                f"{sample.image_path.name}: descartada por nubosidad {cloud_fraction:.1%}"
            )
            logger.info(
                "Brillo nocturno: se omite %s por nubosidad %.1f%% (> %.0f%%)",
                sample.image_path.name,
                100.0 * cloud_fraction,
                100.0 * config.BRIGHTNESS_MAP_MAX_CLOUD_FRACTION_PER_IMAGE,
            )
            continue
        eligible_samples.append(sample)
    if not eligible_samples:
        raise ValueError("No hay capturas utilizables tras descartar nubosidad superior al 90%")
    exposure, gain = _validate_samples(eligible_samples)
    height, width = scientific.shape
    intensity_stack = np.empty((len(eligible_samples), height, width), dtype=np.uint8)
    moon_valid_stack = np.empty((len(eligible_samples), height, width), dtype=bool)
    for index, sample in enumerate(eligible_samples):
        processed = calibration_support._preprocess_image(sample.image_path, scientific_u8)
        cloud_mask = cv2.imread(str(sample.mask_path), cv2.IMREAD_GRAYSCALE)
        if processed is None or cloud_mask is None or cloud_mask.shape != scientific.shape:
            raise ValueError(f"Producto inválido para {sample.image_path.name}")
        small_image, gray = processed
        dilated_clouds = _dilate_cloud_mask(cloud_mask, settings.cloud_safety_margin_px)
        valid = scientific & ~dilated_clouds
        moon = get_moon_context(sample.timestamp)
        moon_excluded = _moon_exclusion_mask(
            azimuth_deg, altitude_deg, moon, settings.moon_exclusion_radius_deg
        ) & scientific
        if config.BRIGHTNESS_MAP_DEBUG:
            _save_sample_debug(debug_dir, sample, small_image, cloud_mask, dilated_clouds, scientific, valid, moon_excluded)
        intensity_stack[index] = gray
        moon_valid_stack[index] = valid & ~moon_excluded
    measured_raw, counts, dispersion, evaluated = _calculate_median_maps(
        intensity_stack, moon_valid_stack, settings.min_valid_samples_per_pixel, settings.block_rows
    )
    measured = _smooth_measured_map(measured_raw, settings.smoothing_sigma_px)
    interpolated = _interpolate_small_holes(
        measured, scientific_u8, settings.max_interpolable_hole_pixels
    )
    midpoint = window_start + timedelta(minutes=duration_minutes / 2.0)
    midpoint_moon = get_moon_context(midpoint)
    midpoint_excluded = _moon_exclusion_mask(
        azimuth_deg, altitude_deg, midpoint_moon, settings.moon_exclusion_radius_deg
    ) & scientific
    indices: dict[str, tuple[float, float, str]] = {}
    for name, region in regions.items():
        indices[name] = _weighted_index(
            measured, evaluated, region & ~midpoint_excluded, weights,
            settings.min_regional_valid_area_fraction,
        )
    indices, interpolated_outer_sectors = _interpolate_missing_outer_sector_indices(indices)
    if interpolated_outer_sectors:
        warnings.append(
            "Sectores exteriores interpolados linealmente: "
            + ", ".join(name.upper() for name in interpolated_outer_sectors)
        )
    all_regions_valid = all(index[2] == QUALITY_VALID for index in indices.values())
    global_value, global_fraction, global_flag = _weighted_index(
        measured, evaluated, scientific & ~midpoint_excluded, weights,
        settings.min_global_valid_area_fraction,
    )
    if not all_regions_valid or global_flag != QUALITY_VALID:
        global_value, global_flag = math.nan, QUALITY_INVALID
    elif interpolated_outer_sectors:
        # El sector estimado debe aportar su área angular completa al índice
        # global. La suma de los índices regionales se pondera siempre por el
        # ángulo sólido real de cada sector.
        numerator = 0.0
        denominator = 0.0
        for name, region in regions.items():
            sector_region = region & ~midpoint_excluded
            sector_area = float(weights[sector_region].sum())
            numerator += indices[name][0] * sector_area
            denominator += sector_area
        global_value = numerator / denominator if denominator > 0.0 else math.nan
    diagnostic_path = (
        debug_dir / f"brightness_diagnostic_{window_start:%Y%m%d_%H}.png"
        if config.BRIGHTNESS_MAP_DEBUG
        else None
    )
    _save_png_products(
        hourly_map_path, diagnostic_path, measured, interpolated, counts, dispersion,
        evaluated, regions, midpoint_excluded,
    )
    cache_path = None
    if cache_root is not None:
        cache_root.mkdir(parents=True, exist_ok=True)
        cache_path = cache_root / f"brillo_horario_{window_start:%Y%m%d_%H00}.npz"
        np.savez(
            cache_path,
            measured=measured,
        )
    moon_excluded_area = float(weights[midpoint_excluded].sum())
    elapsed_seconds = time.perf_counter() - started
    result = {
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "number_of_images_used": len(eligible_samples),
        "brightness_global_moon_excluded": global_value,
        "valid_area_fraction_moon_excluded": global_fraction,
        "moon_altitude_deg": midpoint_moon.get("altitude_deg"),
        "moon_azimuth_deg": midpoint_moon.get("azimuth_deg"),
        "moon_illumination_fraction": midpoint_moon.get("illuminated_fraction"),
        "moon_exclusion_radius_deg": settings.moon_exclusion_radius_deg,
        "moon_excluded_area_fraction": moon_excluded_area / science_area if science_area else math.nan,
        "camera_exposure": exposure, "camera_gain": gain,
        "quality_flag_moon_excluded": global_flag,
        "interpolated_outer_sectors": ",".join(interpolated_outer_sectors),
        "processing_warnings": " | ".join(warnings),
        "elapsed_seconds": round(elapsed_seconds, 3),
        "peak_memory_mib_approx": _peak_memory_mib(),
        "hourly_map_path": str(hourly_map_path),
        "internal_cache_path": str(cache_path) if cache_path else "",
    }
    for name, (brightness, fraction, flag) in indices.items():
        result[f"brightness_{name}_moon_excluded"] = brightness
        result[f"valid_area_fraction_{name}_moon_excluded"] = fraction
        result[f"quality_flag_{name}_moon_excluded"] = flag
    logger.info(
        "Brillo nocturno: %s imágenes, %.1f s, cobertura global %.3f",
        len(eligible_samples), elapsed_seconds, global_fraction,
    )
    return result


def create_nightly_brightness_map(
    cache_root: Path,
    output_path: Path,
    settings: BrightnessMapSettings | None = None,
) -> int:
    """Crear el mapa visual global desde las medianas horarias medidas.

    Las matrices intermedias viven en ``runtime/cache``. El PNG final se
    calcula con sus datos medidos, se suaviza e interpola solo para mostrarlo,
    exactamente como los mapas horarios. No interviene en los indices CSV.
    """
    settings = settings or BrightnessMapSettings()
    cache_field = "measured"
    cache_files = sorted(cache_root.glob("brillo_horario_*.npz"))
    if not cache_files:
        raise FileNotFoundError(f"No hay mapas horarios en cache: {cache_root}")
    geometry, _geometry_path = calibration_support._load_geometry()
    scientific_u8 = calibration_support._create_scientific_mask(geometry)
    scientific = scientific_u8 > 0
    azimuth_deg, altitude_deg = calibration_support.pixel_to_horizontal_grid(
        geometry, settings.process_size
    )
    regions = _region_masks(azimuth_deg, altitude_deg, scientific)
    height, width = scientific.shape
    nightly_raw = np.full((height, width), np.nan, dtype=np.float32)
    valid_hours = np.zeros((height, width), dtype=np.uint16)
    for start in range(0, height, settings.block_rows):
        end = min(height, start + settings.block_rows)
        blocks: list[np.ndarray] = []
        for cache_file in cache_files:
            with np.load(cache_file, allow_pickle=False) as cached:
                if cache_field not in cached:
                    raise ValueError(f"Cache sin brillo con Luna excluida; reprocesar la ventana: {cache_file}")
                measured = cached[cache_field]
                if measured.shape != (height, width):
                    raise ValueError(f"Cache de brillo con forma invalida: {cache_file}")
                blocks.append(measured[start:end])
        stack = np.stack(blocks, axis=0)
        valid = np.isfinite(stack)
        valid_hours[start:end] = valid.sum(axis=0, dtype=np.uint16)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="All-NaN slice encountered", category=RuntimeWarning)
            nightly_raw[start:end] = np.nanmedian(stack, axis=0).astype(np.float32)
    nightly_raw[valid_hours == 0] = np.nan
    smoothed = _smooth_measured_map(nightly_raw, settings.smoothing_sigma_px)
    interpolated = _interpolate_small_holes(
        smoothed, scientific_u8, settings.max_interpolable_hole_pixels
    )
    _save_brightness_png(
        output_path,
        interpolated,
        regions,
        "Luna excluida",
    )
    return len(cache_files)


def render_hourly_brightness_map_from_cache(
    cache_path: Path,
    output_path: Path,
    settings: BrightnessMapSettings | None = None,
) -> None:
    """Volver a dibujar un PNG horario sin releer las capturas originales."""
    settings = settings or BrightnessMapSettings()
    with np.load(cache_path, allow_pickle=False) as cached:
        if "measured" not in cached:
            raise ValueError(f"Cache sin brillo con Luna excluida: {cache_path}")
        measured = cached["measured"]
    geometry, _geometry_path = calibration_support._load_geometry()
    scientific_u8 = calibration_support._create_scientific_mask(geometry)
    scientific = scientific_u8 > 0
    if measured.shape != scientific.shape:
        raise ValueError(f"Cache de brillo con forma invalida: {cache_path}")
    azimuth_deg, altitude_deg = calibration_support.pixel_to_horizontal_grid(
        geometry, settings.process_size
    )
    regions = _region_masks(azimuth_deg, altitude_deg, scientific)
    interpolated = _interpolate_small_holes(
        measured, scientific_u8, settings.max_interpolable_hole_pixels
    )
    _save_brightness_png(output_path, interpolated, regions, "Luna excluida")
