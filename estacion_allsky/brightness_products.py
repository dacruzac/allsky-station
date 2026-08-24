"""Productos operativos del brillo instrumental relativo con Luna excluida.

La adquisicion conserva su CSV por captura. Esta rama genera un CSV horario
por noche, un resumen mensual y mapas visuales independientes.
"""

from __future__ import annotations

import csv
import math
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app import config
from app.modules.limpieza_datos import numeric_series, read_original_csvs
from app.modules.noches import night_window, paths_for_night

from .brightness_map import (
    QUALITY_INVALID,
    QUALITY_VALID,
    BrightnessMapSettings,
    calculate_region_solid_angles,
    create_nightly_brightness_map,
    process_brightness_window,
)
from .product_coherence import remove_manifest, validate_manifest, write_manifest


REGIONS: tuple[tuple[str, str], ...] = (
    ("n", "north"), ("ne", "northeast"), ("e", "east"),
    ("se", "southeast"), ("s", "south"), ("sw", "southwest"),
    ("w", "west"), ("nw", "northwest"), ("zenith", "zenith"),
)

HOURLY_FIELDS = (
    ["night_id", "window_start", "window_end", "number_of_images_used"]
    + ["brightness_global_moon_excluded"]
    + [f"brightness_{long_name}_moon_excluded" for _short_name, long_name in REGIONS]
    + ["valid_area_fraction_global_moon_excluded"]
    + [f"valid_area_fraction_{long_name}_moon_excluded" for _short_name, long_name in REGIONS]
    + ["quality_flag_global_moon_excluded"]
    + [f"quality_flag_{long_name}_moon_excluded" for _short_name, long_name in REGIONS]
    + [
        "moon_altitude_deg", "moon_azimuth_deg", "moon_illumination_fraction",
        "moon_exclusion_radius_deg", "moon_excluded_area_fraction",
        "camera_exposure", "camera_gain",
    ]
)

NIGHTLY_FIELDS = (
    [
        "night_id", "night_start", "night_end", "total_hourly_windows",
        "first_hourly_window", "last_hourly_window",
        "number_of_valid_night_sectors_moon_excluded",
    ]
    + [
        field
        for _short_name, long_name in REGIONS
        for field in (
            f"brightness_night_{long_name}_moon_excluded",
            f"valid_hours_{long_name}_moon_excluded",
            f"quality_flag_night_{long_name}_moon_excluded",
        )
    ]
    + ["brightness_night_global_moon_excluded", "quality_flag_night_global_moon_excluded"]
)

MONTHLY_STATION_SUMMARY_FIELDS = [
    "night_id",
    "cobertura_nubosa_media_area_cielo_pct",
    "brillo_global_medio",
    "brillo_global_cenit_medio",
    "temperatura_media_c",
    "presion_nivel_mar_media_hpa",
    "humedad_media_pct",
    "velocidad_viento_media_kt",
    "racha_viento_max_kt",
    "brillo_sensor_medio_lux",
]


def products_dir(night_id: str) -> Path:
    return paths_for_night(night_id).products / config.BRIGHTNESS_MAP_PRODUCTS_FOLDER


def hourly_csv_path(night_id: str) -> Path:
    return products_dir(night_id) / f"brillo_horario_{night_id}.csv"


def monthly_nightly_csv_path(night_id: str) -> Path:
    paths = paths_for_night(night_id)
    return paths.root.parent / f"brillo_nocturno_{paths.root.parent.name}.csv"


def monthly_station_summary_csv_path(night_id: str) -> Path:
    """Ruta del resumen mensual operativo, con una fila por noche."""
    paths = paths_for_night(night_id)
    return paths.root.parent / f"resumen_mes_{paths.root.parent.name}.csv"


def nightly_map_path(night_id: str) -> Path:
    """Ruta del unico mapa global, calculado siempre con Luna excluida."""
    return products_dir(night_id) / f"brillo_nocturno_{night_id}.png"


def nightly_manifest_path(night_id: str) -> Path:
    return products_dir(night_id) / f"brillo_nocturno_{night_id}.product.json"


def _finite_float(value: object) -> float | None:
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _rounded_number(value: object) -> float:
    parsed = _finite_float(value)
    return math.nan if parsed is None else round(parsed, 2)


def _rounded_or_blank(value: object) -> float | str:
    parsed = _finite_float(value)
    return "" if parsed is None else round(parsed, 2)


def _integer_or_blank(value: object) -> int | str:
    parsed = _finite_float(value)
    return "" if parsed is None else int(math.floor(parsed + 0.5))


def _atomic_upsert_csv(path: Path, fieldnames: list[str], key: str, replacement: dict[str, Any]) -> None:
    """Actualizar una fila sin duplicados ni escrituras parciales."""
    rows: list[dict[str, Any]] = []
    if path.is_file():
        with path.open("r", newline="", encoding="utf-8-sig") as source:
            for source_row in csv.DictReader(source):
                # Un CSV de un esquema histórico puede no contener la clave
                # actual. No perpetuar esas filas convertidas en registros
                # completamente vacíos durante la migración.
                if not str(source_row.get(key, "")).strip():
                    continue
                if source_row.get(key) != str(replacement[key]):
                    rows.append({field: source_row.get(field, "") for field in fieldnames})
    rows.append({field: replacement.get(field, "") for field in fieldnames})
    rows.sort(key=lambda row: str(row.get(key, "")))
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent, text=True
    )
    try:
        with os.fdopen(descriptor, "w", newline="", encoding="utf-8") as destination:
            writer = csv.DictWriter(destination, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            destination.flush()
            os.fsync(destination.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def _value_or_nan(value: object, quality_flag: str) -> float:
    return _rounded_number(value) if quality_flag == QUALITY_VALID else math.nan


def write_hourly_result(night_id: str, result: dict[str, Any]) -> Path:
    """Guardar el único índice lunar, redondeado a dos decimales."""
    global_flag = result.get("quality_flag_moon_excluded", QUALITY_INVALID)
    row: dict[str, Any] = {
        "night_id": night_id,
        "window_start": result["window_start"],
        "window_end": result["window_end"],
        "number_of_images_used": result["number_of_images_used"],
        "brightness_global_moon_excluded": _value_or_nan(
            result.get("brightness_global_moon_excluded"), global_flag
        ),
        "valid_area_fraction_global_moon_excluded": _rounded_number(
            result.get("valid_area_fraction_moon_excluded")
        ),
        "quality_flag_global_moon_excluded": global_flag,
        "moon_altitude_deg": _rounded_number(result.get("moon_altitude_deg")),
        "moon_azimuth_deg": _rounded_number(result.get("moon_azimuth_deg")),
        "moon_illumination_fraction": _rounded_number(result.get("moon_illumination_fraction")),
        "moon_exclusion_radius_deg": _rounded_number(result.get("moon_exclusion_radius_deg")),
        "moon_excluded_area_fraction": _rounded_number(result.get("moon_excluded_area_fraction")),
        "camera_exposure": result.get("camera_exposure", ""),
        "camera_gain": result.get("camera_gain", ""),
    }
    for short_name, long_name in REGIONS:
        flag = result.get(f"quality_flag_{short_name}_moon_excluded", QUALITY_INVALID)
        row[f"brightness_{long_name}_moon_excluded"] = _value_or_nan(
            result.get(f"brightness_{short_name}_moon_excluded"), flag
        )
        row[f"valid_area_fraction_{long_name}_moon_excluded"] = _rounded_number(
            result.get(f"valid_area_fraction_{short_name}_moon_excluded")
        )
        row[f"quality_flag_{long_name}_moon_excluded"] = flag
    path = hourly_csv_path(night_id)
    _atomic_upsert_csv(path, HOURLY_FIELDS, "window_start", row)
    return path


def _read_hourly_rows(night_id: str) -> list[dict[str, str]]:
    path = hourly_csv_path(night_id)
    if not path.is_file():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as source:
        return [row for row in csv.DictReader(source) if row.get("night_id") == night_id]


def read_nightly_summary(night_id: str) -> dict[str, str] | None:
    path = monthly_nightly_csv_path(night_id)
    if path.is_file():
        with path.open("r", newline="", encoding="utf-8-sig") as source:
            for row in csv.DictReader(source):
                if row.get("night_id") == night_id:
                    return dict(row)
    # Los históricos pueden conservar el CSV horario pero no haber sido
    # consolidados aún en el resumen mensual. Reconstruir en memoria evita
    # declarar el producto inválido y no modifica ningún CSV científico.
    return _build_nightly_summary_row(night_id) if _read_hourly_rows(night_id) else None


def moon_exclusion_affects_night(night_id: str) -> bool:
    """Indicar si el radio lunar llega a alcanzar la región científica."""
    for row in _read_hourly_rows(night_id):
        altitude = _finite_float(row.get("moon_altitude_deg"))
        radius = _finite_float(row.get("moon_exclusion_radius_deg"))
        radius = radius if radius is not None else config.MOON_EXCLUSION_RADIUS_DEG
        if altitude is not None and altitude + radius > config.CLOUD_COVER_MIN_ALTITUDE_DEG:
            return True
    return False


def _build_nightly_summary_row(night_id: str) -> dict[str, Any]:
    """Aplicar en memoria la misma consolidación usada por el cierre nocturno."""
    hourly_rows = _read_hourly_rows(night_id)
    starts = sorted(row["window_start"] for row in hourly_rows if row.get("window_start"))
    night_start, night_end = night_window(night_id)
    row: dict[str, Any] = {
        "night_id": night_id,
        "night_start": night_start.isoformat(),
        "night_end": night_end.isoformat(),
        "total_hourly_windows": len(hourly_rows),
        "first_hourly_window": starts[0] if starts else "",
        "last_hourly_window": starts[-1] if starts else "",
    }
    solid_angles = calculate_region_solid_angles(BrightnessMapSettings())
    sector_values: dict[str, float] = {}
    valid_sector_count = 0
    for _short_name, long_name in REGIONS:
        values = [
            value
            for source in hourly_rows
            if source.get(f"quality_flag_{long_name}_moon_excluded") == QUALITY_VALID
            for value in [_finite_float(source.get(f"brightness_{long_name}_moon_excluded"))]
            if value is not None
        ]
        valid_hours = len(values)
        is_valid = valid_hours > 0
        mean_value = math.fsum(values) / valid_hours if is_valid else math.nan
        row[f"brightness_night_{long_name}_moon_excluded"] = _rounded_number(mean_value)
        row[f"valid_hours_{long_name}_moon_excluded"] = valid_hours
        row[f"quality_flag_night_{long_name}_moon_excluded"] = (
            QUALITY_VALID if is_valid else QUALITY_INVALID
        )
        if is_valid:
            sector_values[long_name] = mean_value
            valid_sector_count += 1
    row["number_of_valid_night_sectors_moon_excluded"] = valid_sector_count
    if valid_sector_count == len(REGIONS):
        numerator = math.fsum(
            sector_values[long_name] * solid_angles[short_name]
            for short_name, long_name in REGIONS
        )
        denominator = math.fsum(solid_angles[short_name] for short_name, _long_name in REGIONS)
        row["brightness_night_global_moon_excluded"] = _rounded_number(numerator / denominator)
        row["quality_flag_night_global_moon_excluded"] = QUALITY_VALID
    else:
        row["brightness_night_global_moon_excluded"] = math.nan
        row["quality_flag_night_global_moon_excluded"] = QUALITY_INVALID
    return row


def update_nightly_summary(night_id: str) -> Path:
    """Consolidar desde el CSV horario, sin releer imágenes."""
    row = _build_nightly_summary_row(night_id)
    path = monthly_nightly_csv_path(night_id)
    _atomic_upsert_csv(path, NIGHTLY_FIELDS, "night_id", row)
    return path


def _night_mode_data(data: Any):
    """Elegir NOCHE sin descartar históricos anteriores a la columna mode."""
    if "mode" not in data.columns:
        return data
    modes = data["mode"].astype("string").str.strip().str.upper()
    return data.loc[modes == config.MODE_NIGHT].copy()


def _mean_measurement(
    data: Any, column: str, invalid_values: tuple[float, ...] = ()
) -> float | str:
    values = numeric_series(data, column)
    if values is None:
        return ""
    for invalid_value in invalid_values:
        values = values.mask(values == invalid_value)
    valid = values.dropna()
    if valid.empty:
        return ""
    return _rounded_or_blank(math.fsum(float(value) for value in valid) / len(valid))


def _max_measurement(data: Any, column: str) -> float | str:
    values = numeric_series(data, column)
    if values is None:
        return ""
    valid = values.dropna()
    if valid.empty:
        return ""
    return _rounded_or_blank(valid.max())


def _nightly_brightness_or_blank(
    summary: dict[str, str], value_field: str, quality_field: str
) -> float | str:
    if summary.get(quality_field) != QUALITY_VALID:
        return ""
    return _rounded_or_blank(summary.get(value_field))


def update_monthly_station_summary(night_id: str) -> Path:
    """Actualizar una fila mensual con promedios de NOCHE y brillo validado.

    Los valores ausentes (sensor no conectado, cálculo no disponible o dato de
    error) quedan vacíos. En particular, ``-999`` y ``-1`` nunca se promedian.
    """
    paths = paths_for_night(night_id)
    data, _used_csvs, _notes = read_original_csvs([paths.csv_path], night_id)
    night_data = _night_mode_data(data) if not data.empty else data
    brightness_summary = read_nightly_summary(night_id) or {}
    row: dict[str, Any] = {
        "night_id": night_id,
        "cobertura_nubosa_media_area_cielo_pct": _mean_measurement(
            night_data, "cobertura_nubes_area_cielo_pct"
        ),
        "brillo_global_medio": _nightly_brightness_or_blank(
            brightness_summary,
            "brightness_night_global_moon_excluded",
            "quality_flag_night_global_moon_excluded",
        ),
        "brillo_global_cenit_medio": _nightly_brightness_or_blank(
            brightness_summary,
            "brightness_night_zenith_moon_excluded",
            "quality_flag_night_zenith_moon_excluded",
        ),
        "temperatura_media_c": _mean_measurement(night_data, "temperatura_ext"),
        "presion_nivel_mar_media_hpa": _mean_measurement(
            night_data, "pressure_sea_level_hpa"
        ),
        "humedad_media_pct": _mean_measurement(night_data, "humedad_ext"),
        "velocidad_viento_media_kt": _integer_or_blank(
            _mean_measurement(night_data, "wind_speed_kt")
        ),
        "racha_viento_max_kt": _integer_or_blank(
            _max_measurement(night_data, "wind_gust_kt")
        ),
        "brillo_sensor_medio_lux": _mean_measurement(
            night_data, "lux", (float(config.LIGHT_ERROR_VALUE),)
        ),
    }
    path = monthly_station_summary_csv_path(night_id)
    _atomic_upsert_csv(path, MONTHLY_STATION_SUMMARY_FIELDS, "night_id", row)
    return path


def _cache_root(night_id: str) -> Path:
    return config.BRIGHTNESS_MAP_CACHE_ROOT / "hourly_maps" / night_id


def _all_clouds_result(window_start: datetime) -> dict[str, Any]:
    result: dict[str, Any] = {
        "window_start": window_start.isoformat(),
        "window_end": (window_start + timedelta(minutes=config.BRIGHTNESS_MAP_WINDOW_MINUTES)).isoformat(),
        "number_of_images_used": 0,
        "quality_flag_moon_excluded": QUALITY_INVALID,
        "processing_warnings": "Todas las capturas superaron el límite de nubosidad por imagen",
    }
    for short_name, _long_name in REGIONS:
        result[f"quality_flag_{short_name}_moon_excluded"] = QUALITY_INVALID
    return result


def coherent_nightly_brightness_map(
    night_id: str,
    summary: dict[str, str] | None,
    map_path: Path | None,
) -> tuple[Path | None, str]:
    """Aceptar el mapa solo si pertenece al mismo cierre científico."""
    if (summary or {}).get("quality_flag_night_global_moon_excluded") != QUALITY_VALID:
        return None, "resumen global inválido"
    valid, reason = validate_manifest(
        nightly_manifest_path(night_id),
        product="brightness_moon_excluded",
        night_id=night_id,
        hourly_csv=hourly_csv_path(night_id),
        summary=summary,
        map_path=map_path,
    )
    return (map_path, reason) if valid else (None, reason)


def finalize_nightly_brightness(
    night_id: str, logger: Any | None = None
) -> tuple[Path, Path | None]:
    """Cerrar la noche y crear su único mosaico, siempre sin Luna."""
    monthly_csv = update_nightly_summary(night_id)
    station_summary_csv = update_monthly_station_summary(night_id)
    map_path = nightly_map_path(night_id)
    manifest_path = nightly_manifest_path(night_id)
    remove_manifest(manifest_path)
    number_of_hourly_maps = 0
    try:
        number_of_hourly_maps = create_nightly_brightness_map(
            _cache_root(night_id), map_path, BrightnessMapSettings()
        )
    except FileNotFoundError:
        if logger is not None:
            logger.warning(
                "Resumen de brillo actualizado sin mapa verificable: no hay cache horario para %s",
                night_id,
            )
    summary = read_nightly_summary(night_id)
    if (
        number_of_hourly_maps > 0
        and summary is not None
        and summary.get("quality_flag_night_global_moon_excluded") == QUALITY_VALID
        and hourly_csv_path(night_id).is_file()
        and map_path.is_file()
    ):
        write_manifest(
            manifest_path,
            product="brightness_moon_excluded",
            night_id=night_id,
            hourly_csv=hourly_csv_path(night_id),
            summary=summary,
            map_path=map_path,
        )
    coherent_map, coherence_reason = coherent_nightly_brightness_map(
        night_id, summary, map_path
    )
    if logger is not None:
        logger.info(
            "Brillo nocturno finalizado: %s; resumen mensual: %s "
            "(%s mapas horarios; coherencia: %s)",
            monthly_csv, station_summary_csv, number_of_hourly_maps, coherence_reason,
        )
    return monthly_csv, coherent_map


def process_hourly_window(night_id: str, window_start: datetime, logger: Any) -> dict[str, Any]:
    """Procesar una hora cerrada; el resumen mensual se actualiza al cierre."""
    paths = paths_for_night(night_id)
    try:
        result = process_brightness_window(
            night_root=paths.root, window_start=window_start,
            duration_minutes=config.BRIGHTNESS_MAP_WINDOW_MINUTES,
            output_root=products_dir(night_id), settings=BrightnessMapSettings(), logger=logger,
            cloud_masks_dir=config.BRIGHTNESS_MAP_CACHE_ROOT / "cloud_masks" / night_id,
            debug_root=paths.products / config.DEBUG_ROOT_FOLDER / config.BRIGHTNESS_MAP_DEBUG_FOLDER,
            cache_root=_cache_root(night_id),
        )
    except ValueError as exc:
        if "No hay capturas utilizables tras descartar nubosidad" not in str(exc):
            raise
        result = _all_clouds_result(window_start)
        logger.info("Ventana de brillo sin capturas utilizables: %s", window_start.isoformat())
    hourly_path = write_hourly_result(night_id, result)
    invalid_regions = [
        long_name for short_name, long_name in REGIONS
        if result.get(f"quality_flag_{short_name}_moon_excluded") != QUALITY_VALID
    ]
    if result.get("quality_flag_moon_excluded") != QUALITY_VALID:
        logger.warning(
            "Ventana de brillo INVALID (%s): cobertura sin Luna=%.3f; sectores invalidos=%s",
            result["window_start"], result.get("valid_area_fraction_moon_excluded", math.nan),
            ",".join(invalid_regions) or "ninguno",
        )
    logger.info("Brillo horario guardado: %s", hourly_path)
    return result
