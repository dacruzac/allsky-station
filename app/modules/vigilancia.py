"""Metricas de tiempo efectivo de vigilancia durante el modo NOCHE."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
import math
from pathlib import Path

import pandas as pd

from app import config
from app.modules.noches import NightPaths, night_window


Interval = tuple[datetime, datetime]


def _local_naive(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    # El CSV científico guarda hora local sin zona y el diagnóstico se emite
    # desde el mismo reloj con su offset. Comparar la hora de pared evita que
    # una ejecución de análisis sin el .env desplace todos los segmentos.
    return parsed.replace(tzinfo=None)


def _merge(intervals: list[Interval]) -> list[Interval]:
    ordered = sorted((start, end) for start, end in intervals if end > start)
    merged: list[list[datetime]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(start, end) for start, end in merged]


def _intersection(intervals: list[Interval], windows: list[Interval]) -> list[Interval]:
    intersections: list[Interval] = []
    for start, end in intervals:
        for window_start, window_end in windows:
            clipped_start = max(start, window_start)
            clipped_end = min(end, window_end)
            if clipped_end > clipped_start:
                intersections.append((clipped_start, clipped_end))
    return _merge(intersections)


def _seconds(intervals: list[Interval]) -> float:
    return sum((end - start).total_seconds() for start, end in _merge(intervals))


def _has_closed_night_boundaries(data: pd.DataFrame) -> bool:
    """Indicar si el CSV permite reconstruir ambos cruces del modo NOCHE."""
    if data.empty or "_timestamp" not in data or "mode" not in data:
        return False
    ordered = data.dropna(subset=["_timestamp"]).sort_values("_timestamp")
    modes = ordered["mode"].astype("string").str.strip().str.upper().tolist()
    night_positions = [index for index, mode in enumerate(modes) if mode == config.MODE_NIGHT]
    if not night_positions:
        return False
    first, last = night_positions[0], night_positions[-1]
    if first == 0 or last == len(ordered) - 1:
        return False
    timestamps = [pd.Timestamp(value).to_pydatetime().replace(tzinfo=None) for value in ordered["_timestamp"]]
    maximum_gap_s = max(300.0, config.ACQUISITION_INTERVAL_MINUTES * 60.0 * 2.5)
    return (
        modes[first - 1] != config.MODE_NIGHT
        and modes[last + 1] != config.MODE_NIGHT
        and (timestamps[first] - timestamps[first - 1]).total_seconds() <= maximum_gap_s
        and (timestamps[last + 1] - timestamps[last]).total_seconds() <= maximum_gap_s
    )


def _aligned_capture_times(windows: list[Interval]) -> list[datetime]:
    """Enumerar la misma rejilla de reloj que usa la adquisición científica."""
    interval_s = int(config.ACQUISITION_INTERVAL_MINUTES) * 60
    if interval_s <= 0 or 86400 % interval_s:
        return []
    scheduled: list[datetime] = []
    for start, end in _merge(windows):
        midnight = start.replace(hour=0, minute=0, second=0, microsecond=0)
        elapsed_s = (start - midnight).total_seconds()
        cycle = math.ceil(elapsed_s / interval_s - 1e-12)
        current = midnight + timedelta(seconds=cycle * interval_s)
        while current <= end:
            scheduled.append(current)
            current += timedelta(seconds=interval_s)
    return scheduled


def _acquisition_completion(
    data: pd.DataFrame,
    night_windows: list[Interval],
    reliable_window: bool,
) -> dict[str, object]:
    """Calcular completitud solo cuando los límites temporales son fiables."""
    unavailable = {
        "vigilancia_capturas_previstas": None,
        "vigilancia_capturas_realizadas": None,
        "vigilancia_completitud_adquisicion_pct": None,
    }
    if not reliable_window or not night_windows:
        return unavailable
    scheduled = _aligned_capture_times(night_windows)
    if not scheduled or data.empty or "_timestamp" not in data or "mode" not in data:
        return unavailable
    timestamps: set[datetime] = set()
    for _, row in data.iterrows():
        if str(row.get("mode", "")).strip().upper() != config.MODE_NIGHT:
            continue
        if "imagen" in data and not str(row.get("imagen", "")).strip():
            continue
        timestamp = pd.Timestamp(row.get("_timestamp")).to_pydatetime().replace(tzinfo=None)
        if any(start <= timestamp <= end for start, end in night_windows):
            timestamps.add(timestamp)
    expected = len(scheduled)
    completed = len(timestamps)
    return {
        "vigilancia_capturas_previstas": expected,
        "vigilancia_capturas_realizadas": completed,
        "vigilancia_completitud_adquisicion_pct": round(100.0 * completed / expected, 2),
    }


def _scientific_delay_metrics(diagnostic_rows: list[dict[str, str]]) -> dict[str, object]:
    """Resumir el retraso confirmado al entrar en el siguiente ciclo científico.

    El controlador compara su ``timestamp`` de inicio de ciclo con la rejilla
    programada. No representa el instante interno en que ``rpicam-still``
    comienza físicamente la exposición.
    """
    delays: list[float] = []
    for row in diagnostic_rows:
        raw = str(row.get("scientific_capture_delay_s", "")).strip()
        if not raw:
            continue
        try:
            value = float(raw)
        except ValueError:
            continue
        if math.isfinite(value) and value >= 0:
            delays.append(value)
    if not delays:
        return {
            "vigilancia_retraso_captura_muestras": 0,
            "vigilancia_retraso_captura_medio_s": None,
            "vigilancia_retraso_captura_max_s": None,
            "vigilancia_retraso_captura_p95_s": None,
        }
    series = pd.Series(delays, dtype=float)
    return {
        "vigilancia_retraso_captura_muestras": len(delays),
        "vigilancia_retraso_captura_medio_s": round(float(series.mean()), 3),
        "vigilancia_retraso_captura_max_s": round(float(series.max()), 3),
        "vigilancia_retraso_captura_p95_s": round(float(series.quantile(0.95)), 3),
    }


def _subtract(intervals: list[Interval], masks: list[Interval]) -> list[Interval]:
    """Return the parts of ``intervals`` not covered by any mask."""
    result = _merge(intervals)
    for mask_start, mask_end in _merge(masks):
        remaining: list[Interval] = []
        for start, end in result:
            if mask_end <= start or mask_start >= end:
                remaining.append((start, end))
                continue
            if mask_start > start:
                remaining.append((start, min(mask_start, end)))
            if mask_end < end:
                remaining.append((max(mask_end, start), end))
        result = remaining
    return _merge(result)


def _night_windows(data: pd.DataFrame) -> list[Interval]:
    if data.empty or "_timestamp" not in data or "mode" not in data:
        return []
    ordered = data.dropna(subset=["_timestamp"]).sort_values("_timestamp")
    rows = [row for _, row in ordered.iterrows()]
    intervals: list[Interval] = []
    position = 0

    def timestamp(row) -> datetime:
        return pd.Timestamp(row["_timestamp"]).to_pydatetime().replace(tzinfo=None)

    def boundary(left, right) -> datetime:
        left_time, right_time = timestamp(left), timestamp(right)
        try:
            left_altitude = float(left.get("altura_solar_deg"))
            right_altitude = float(right.get("altura_solar_deg"))
            fraction = (float(config.NIGHT_SOLAR_ALTITUDE_DEG) - left_altitude) / (
                right_altitude - left_altitude
            )
            if 0.0 <= fraction <= 1.0:
                return left_time + (right_time - left_time) * fraction
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        return left_time + (right_time - left_time) / 2

    while position < len(rows):
        if str(rows[position].get("mode", "")).strip().upper() != config.MODE_NIGHT:
            position += 1
            continue
        first = position
        while (
            position + 1 < len(rows)
            and str(rows[position + 1].get("mode", "")).strip().upper()
            == config.MODE_NIGHT
        ):
            position += 1
        last = position
        start = timestamp(rows[first])
        if first > 0:
            start = boundary(rows[first - 1], rows[first])
        end = timestamp(rows[last])
        if last + 1 < len(rows):
            end = boundary(rows[last], rows[last + 1])
        if end > start:
            intervals.append((start, end))
        position += 1
    return _merge(intervals)


def _astronomical_night_windows(night_id: str) -> list[Interval]:
    """Calculate the complete -15 degree window, including acquisition outages."""
    if config.MODE_DEFINITION_METHOD != "solar_altitude":
        return []
    from estacion_allsky.astronomy import get_solar_altitude

    start, end = night_window(night_id)
    threshold = float(config.NIGHT_SOLAR_ALTITUDE_DEG)
    step = timedelta(minutes=10)
    samples = [start]
    while samples[-1] < end:
        samples.append(min(end, samples[-1] + step))

    def inside(moment: datetime) -> bool:
        return float(get_solar_altitude(moment)) <= threshold

    intervals: list[Interval] = []
    current_start = start if inside(start) else None
    left = samples[0]
    left_inside = inside(left)
    for right in samples[1:]:
        right_inside = inside(right)
        if right_inside != left_inside:
            low, high = left, right
            low_inside = left_inside
            for _ in range(24):
                middle = low + (high - low) / 2
                if inside(middle) == low_inside:
                    low = middle
                else:
                    high = middle
            crossing = low + (high - low) / 2
            if right_inside:
                current_start = crossing
            elif current_start is not None:
                intervals.append(
                    (
                        current_start.replace(tzinfo=None),
                        crossing.replace(tzinfo=None),
                    )
                )
                current_start = None
        left, left_inside = right, right_inside
    if current_start is not None:
        intervals.append((current_start.replace(tzinfo=None), end.replace(tzinfo=None)))
    return _merge(intervals)


def _photo_intervals(data: pd.DataFrame) -> tuple[list[Interval], int]:
    intervals: list[Interval] = []
    missing_exposure = 0
    if data.empty:
        return intervals, missing_exposure
    for _, row in data.iterrows():
        if str(row.get("mode", "")).strip().upper() != config.MODE_NIGHT:
            continue
        try:
            exposure_s = float(row.get("shutter_s"))
        except (TypeError, ValueError):
            exposure_s = 0.0
        if exposure_s <= 0:
            missing_exposure += 1
            continue
        start = pd.Timestamp(row["_timestamp"]).to_pydatetime().replace(tzinfo=None)
        intervals.append(
            (start, start + pd.Timedelta(seconds=exposure_s).to_pytimedelta())
        )
    return intervals, missing_exposure


def _diagnostic_paths(paths: NightPaths) -> list[Path]:
    candidates = [
        paths.data / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME,
        paths.root
        / config.METEOR_VIDEO_OPERATION_ROOT_NAME
        / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME,
    ]
    for legacy_name in config.METEOR_VIDEO_LEGACY_ROOT_NAMES:
        candidates.extend(
            [
                paths.root / legacy_name / "diagnostico_videos_meteoros.csv",
                paths.root / legacy_name / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME,
            ]
        )
    return list(dict.fromkeys(candidates))


def _video_intervals(
    paths: NightPaths,
) -> tuple[list[Interval], int, list[str], list[dict[str, str]]]:
    intervals: list[Interval] = []
    seen: set[tuple[str, str, str]] = set()
    sources: list[str] = []
    rows_used = 0
    diagnostic_rows: list[dict[str, str]] = []
    seen_rows: set[tuple[str, str, str, str, str]] = set()
    for csv_path in _diagnostic_paths(paths):
        if not csv_path.is_file():
            continue
        sources.append(str(csv_path.relative_to(paths.root)))
        try:
            with csv_path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        except OSError:
            continue
        for row in rows:
            row_key = (
                str(row.get("segment_start", "")),
                str(row.get("segment_end", "")),
                str(row.get("video_path", "")),
                str(row.get("status", "")),
                str(row.get("error", "")),
            )
            if row_key not in seen_rows:
                seen_rows.add(row_key)
                diagnostic_rows.append(row)
            if str(row.get("status", "")).strip().lower() not in {
                "completed",
                "completed_recovered",
            }:
                continue
            key = (
                str(row.get("segment_start", "")),
                str(row.get("segment_end", "")),
                str(row.get("video_path", "")),
            )
            if key in seen:
                continue
            seen.add(key)
            start = _local_naive(row.get("segment_start"))
            end = _local_naive(row.get("segment_end"))
            if start is None or end is None or end <= start:
                continue
            intervals.append((start, end))
            rows_used += 1
    return intervals, rows_used, sources, diagnostic_rows


def _loss_reason_windows(
    diagnostic_rows: list[dict[str, str]], photo_intervals: list[Interval]
) -> dict[str, list[Interval]]:
    """Associate every diagnosed acquisition cycle with one loss cause."""
    reasons: dict[str, list[Interval]] = {
        "cloud_threshold": [],
        "cloud_cooldown": [],
        "video_error": [],
        "transition_margin": [],
    }
    ordered_photos = sorted(photo_intervals)
    for row in diagnostic_rows:
        row_start = _local_naive(row.get("segment_start"))
        next_capture = _local_naive(row.get("next_scientific_capture_time"))
        if row_start is None or next_capture is None or next_capture <= row_start:
            continue

        # The diagnostic row is emitted just after processing the scientific
        # image. Include the non-exposure part of that same cycle in its cause.
        candidates = [interval for interval in ordered_photos if interval[0] <= row_start]
        cycle_start = candidates[-1][1] if candidates else row_start
        if cycle_start >= next_capture:
            cycle_start = row_start

        status = str(row.get("status", "")).strip().lower()
        error = str(row.get("error", "")).strip().lower()
        if error == "cloud_coverage_above_threshold":
            reason = "cloud_threshold"
        elif error == "cloud_cooldown":
            reason = "cloud_cooldown"
        elif status == "video_error":
            reason = "video_error"
        else:
            reason = "transition_margin"
        reasons[reason].append((cycle_start, next_capture))
    return reasons


def calculate_night_surveillance(
    data: pd.DataFrame, paths: NightPaths
) -> dict[str, object]:
    """Calcula fotos, video, union y huecos, sin contar solapes dos veces."""
    astronomical_window = False
    try:
        night_windows = _astronomical_night_windows(paths.night_id)
    except Exception:
        night_windows = []
    if night_windows:
        astronomical_window = True
        denominator_method = (
            "ventana astronomica completa con altura solar <= -15 grados"
        )
    else:
        night_windows = _night_windows(data)
        denominator_method = (
            "bloques NOCHE con cruces de -15 grados interpolados; "
            "punto medio si falta altura solar"
        )
    total_s = _seconds(night_windows)
    photo_raw, missing_exposure = _photo_intervals(data)
    video_raw, video_rows, diagnostic_sources, diagnostic_rows = _video_intervals(paths)
    photo = _intersection(photo_raw, night_windows)
    video = _intersection(video_raw, night_windows)
    combined = _merge([*photo, *video])
    photo_s = _seconds(photo)
    video_s = _seconds(video)
    covered_s = _seconds(combined)
    uncovered_s = max(0.0, total_s - covered_s)

    uncovered_intervals = _subtract(night_windows, combined)
    reason_windows = _loss_reason_windows(diagnostic_rows, photo_raw)
    loss_seconds: dict[str, float] = {}
    remaining_loss = uncovered_intervals
    # Priority makes the categories mutually exclusive even if a malformed or
    # duplicated diagnostic happens to overlap another cycle.
    for reason in (
        "cloud_threshold",
        "cloud_cooldown",
        "video_error",
        "transition_margin",
    ):
        attributed = _intersection(remaining_loss, reason_windows[reason])
        loss_seconds[reason] = _seconds(attributed)
        remaining_loss = _subtract(remaining_loss, attributed)
    loss_seconds["other"] = _seconds(remaining_loss)
    cloud_loss_s = loss_seconds["cloud_threshold"] + loss_seconds["cloud_cooldown"]
    completion = _acquisition_completion(
        data,
        night_windows,
        astronomical_window or _has_closed_night_boundaries(data),
    )
    delay_metrics = _scientific_delay_metrics(diagnostic_rows)

    def percent(value: float) -> float | None:
        return round(100.0 * value / total_s, 3) if total_s > 0 else None

    return {
        "vigilancia_metodo": denominator_method,
        "vigilancia_noche_duracion_s": round(total_s, 3),
        "vigilancia_noche_duracion_h": round(total_s / 3600.0, 3),
        "vigilancia_fotos_s": round(photo_s, 3),
        "vigilancia_fotos_pct": percent(photo_s),
        "vigilancia_video_s": round(video_s, 3),
        "vigilancia_video_pct": percent(video_s),
        "vigilancia_total_s": round(covered_s, 3),
        "vigilancia_total_pct": percent(covered_s),
        "vigilancia_sin_captura_s": round(uncovered_s, 3),
        "vigilancia_sin_captura_pct": percent(uncovered_s),
        "vigilancia_perdida_nubosidad_s": round(cloud_loss_s, 3),
        "vigilancia_perdida_nubosidad_pct": percent(cloud_loss_s),
        "vigilancia_perdida_nubosidad_umbral_s": round(loss_seconds["cloud_threshold"], 3),
        "vigilancia_perdida_nubosidad_umbral_pct": percent(loss_seconds["cloud_threshold"]),
        "vigilancia_perdida_nubosidad_espera_s": round(loss_seconds["cloud_cooldown"], 3),
        "vigilancia_perdida_nubosidad_espera_pct": percent(loss_seconds["cloud_cooldown"]),
        "vigilancia_perdida_error_video_s": round(loss_seconds["video_error"], 3),
        "vigilancia_perdida_error_video_pct": percent(loss_seconds["video_error"]),
        "vigilancia_perdida_cambios_margen_s": round(loss_seconds["transition_margin"], 3),
        "vigilancia_perdida_cambios_margen_pct": percent(loss_seconds["transition_margin"]),
        "vigilancia_perdida_otros_s": round(loss_seconds["other"], 3),
        "vigilancia_perdida_otros_pct": percent(loss_seconds["other"]),
        "vigilancia_fotos_contadas": len(photo),
        "vigilancia_fotos_sin_exposicion_valida": missing_exposure,
        "vigilancia_videos_contados": video_rows,
        "vigilancia_fuentes_video": ", ".join(diagnostic_sources) or "ninguna",
        **completion,
        **delay_metrics,
    }
