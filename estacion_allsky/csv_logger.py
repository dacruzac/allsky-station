import csv
import math
import os
import tempfile

from app import config
from .utils import get_observation_night_date
from app.modules.noches import ensure_night, night_id_for_datetime


def calculate_sea_level_pressure(pressure_hpa, altitude_m):
    """Reduce valid station pressure to mean sea level pressure in hPa."""
    try:
        pressure = float(pressure_hpa)
        altitude = float(altitude_m)
    except (TypeError, ValueError):
        return config.SENSOR_ERROR_VALUE

    if not math.isfinite(pressure) or pressure <= 0 or pressure == config.SENSOR_ERROR_VALUE:
        return config.SENSOR_ERROR_VALUE

    base = 1 - altitude / 44330.0
    if base <= 0:
        return config.SENSOR_ERROR_VALUE

    return round(pressure / base ** 5.255, 1)


def _row_for_header(row, target_header):
    """Map a current row by column name, never by its physical position."""
    values_by_column = dict(zip(config.CSV_HEADER, row))
    return [values_by_column.get(column, "") for column in target_header]


def get_nightly_csv_file(timestamp):
    """Return the CSV file path for an observation night."""
    night = night_id_for_datetime(timestamp)
    return str(ensure_night(night).csv_path)


def csv_header_for_append(csv_path):
    """Return the header to use, preserving existing CSV schemas unchanged."""
    if not os.path.exists(csv_path):
        return config.CSV_HEADER, True

    with open(csv_path, "r", newline="") as csv_file:
        reader = csv.reader(csv_file)
        rows = list(reader)

    if not rows:
        return config.CSV_HEADER, True

    return rows[0], False


def ensure_csv_columns(csv_path):
    """Migrate an existing CSV to the current named-column schema atomically.

    Known columns are reordered into ``config.CSV_HEADER``.  Any unknown
    historic columns are retained after it, so no data is dropped or renamed.
    """
    header, file_is_new = csv_header_for_append(csv_path)
    if file_is_new:
        return header, True

    if len(header) != len(set(header)):
        raise ValueError(f"CSV con columnas duplicadas, no migrable de forma segura: {csv_path}")

    extra_columns = [column for column in header if column not in config.CSV_HEADER]
    updated_header = list(config.CSV_HEADER) + extra_columns
    if header == updated_header:
        return header, False

    with open(csv_path, "r", newline="") as csv_file:
        rows = list(csv.reader(csv_file))
    directory = os.path.dirname(csv_path) or "."
    file_descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(csv_path)}.", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(file_descriptor, "w", newline="") as csv_file:
            writer = csv.writer(csv_file)
            writer.writerow(updated_header)
            for old_row in rows[1:]:
                values_by_column = dict(zip(header, old_row))
                writer.writerow([values_by_column.get(column, "") for column in updated_header])
            csv_file.flush()
            os.fsync(csv_file.fileno())
        os.replace(temporary_path, csv_path)
    except Exception:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        raise
    return updated_header, False


def build_observation_row(
    timestamp,
    mode,
    relative_image_path,
    gain,
    shutter_seconds,
    capture_time,
    mean_brightness,
    measurements,
    cloud_cover=None,
    astronomical_data=None,
):
    """Build one CSV row for an observation."""
    sea_level_pressure = calculate_sea_level_pressure(
        measurements.get("presion_ext"),
        config.STATION_ALTITUDE_M,
    )
    cloud_cover = cloud_cover or {}
    astronomical_data = astronomical_data or {}
    return [
        timestamp.isoformat(),
        mode,
        relative_image_path,
        gain,
        shutter_seconds,
        capture_time,
        mean_brightness,
        measurements["lux"],
        measurements.get("light_ch0"),
        measurements.get("light_ch1"),
        measurements.get("light_gain"),
        measurements.get("light_integration_ms"),
        measurements.get("light_status"),
        measurements["temperatura_ext"],
        measurements["humedad_ext"],
        measurements["presion_ext"],
        sea_level_pressure,
        measurements["temperatura_int"],
        measurements["humedad_int"],
        measurements["presion_int"],
        measurements["cpu_temp"],
        measurements["wind_speed_kt"],
        measurements["wind_gust_kt"],
        measurements.get("wind_sample_seconds"),
        measurements.get("wind_pulse_count"),
        measurements["wind_direction_deg"],
        measurements["wind_direction_cardinal"],
        cloud_cover.get("cobertura_nubes_pixeles_pct"),
        cloud_cover.get("cobertura_nubes_area_cielo_pct"),
        astronomical_data.get("altura_solar_deg"),
        astronomical_data.get("altura_lunar_deg"),
        astronomical_data.get("fraccion_iluminada_luna_pct"),
    ]


def append_row(csv_path, row):
    """Append one row to a CSV file, creating the header when needed."""
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    header, file_is_new = ensure_csv_columns(csv_path)

    with open(csv_path, "a", newline="") as csv_file:
        writer = csv.writer(csv_file)

        if file_is_new:
            writer.writerow(config.CSV_HEADER)

        writer.writerow(_row_for_header(row, header))


def append_observation(
    timestamp,
    mode,
    relative_image_path,
    gain,
    shutter_seconds,
    capture_time,
    mean_brightness,
    measurements,
    logger,
    cloud_cover=None,
    astronomical_data=None,
):
    """Append one observation to the CSV of its observation night."""
    row = build_observation_row(
        timestamp,
        mode,
        relative_image_path,
        gain,
        shutter_seconds,
        capture_time,
        mean_brightness,
        measurements,
        cloud_cover,
        astronomical_data,
    )
    csv_path = get_nightly_csv_file(timestamp)
    try:
        append_row(csv_path, row)
    except Exception:
        logger.exception("No se pudo escribir CSV nocturno: %s", csv_path)
        raise
