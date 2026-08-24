"""Lectura robusta de CSV originales para productos locales."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import pandas as pd
import numpy as np

from app import config
from app.modules.noches import night_window


def read_original_csvs(csv_paths: list[Path], night_id: str) -> tuple[pd.DataFrame, list[str], list[str]]:
    """Return ordered, de-duplicated records without changing source CSV files.

    Returns ``(data, used_paths, notes)``. Missing columns are deliberately not
    created: callers can report their absence rather than fabricate values.
    """
    frames: list[pd.DataFrame] = []
    used: list[str] = []
    notes: list[str] = []
    for path in csv_paths:
        if not path.is_file():
            notes.append(f"CSV no encontrado: {path}")
            continue
        try:
            frame = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        except (OSError, UnicodeError, csv.Error, pd.errors.ParserError) as exc:
            notes.append(f"CSV no legible {path}: {exc}")
            continue
        if "timestamp" not in frame.columns:
            notes.append(f"CSV sin columna timestamp: {path}")
            continue
        frame["_source_csv"] = str(path)
        frames.append(frame)
        used.append(str(path))

    if not frames:
        return pd.DataFrame(), used, notes

    data = pd.concat(frames, ignore_index=True, sort=False)
    original_rows = int(len(data))
    # Los CSV de la Raspberry pueden traer el sufijo ``+00:00``, mientras que
    # otros históricos usan horas sin zona. El ciclo se define por la hora que
    # aparece en el registro (18:00--17:59), así que normalizamos ambos casos
    # a esa hora civil sin zona antes de compararlos con ``night_window``.
    timestamps = pd.to_datetime(data["timestamp"], errors="coerce", format="mixed")
    if isinstance(timestamps.dtype, pd.DatetimeTZDtype):
        timestamps = timestamps.dt.tz_localize(None)
    data["_timestamp"] = timestamps
    invalid_timestamps = int(data["_timestamp"].isna().sum())
    if invalid_timestamps:
        notes.append(f"Registros ignorados por timestamp no interpretable: {invalid_timestamps}")
    data = data.dropna(subset=["_timestamp"])
    start, end = night_window(night_id)
    start_naive, end_naive = start.replace(tzinfo=None), end.replace(tzinfo=None)
    data = data[(data["_timestamp"] >= start_naive) & (data["_timestamp"] <= end_naive)]
    duplicate_columns = [column for column in ("timestamp", "imagen", "mode") if column in data.columns]
    before = len(data)
    if duplicate_columns:
        data = data.drop_duplicates(subset=duplicate_columns, keep="last")
    removed = before - len(data)
    if removed:
        notes.append(f"Registros duplicados descartados: {removed}")
    data = data.sort_values("_timestamp").reset_index(drop=True)
    data.attrs["source_rows"] = original_rows
    data.attrs["invalid_timestamp_rows"] = invalid_timestamps
    data.attrs["duplicate_rows"] = removed
    return data, used, notes


def numeric_series(data: pd.DataFrame, column: str) -> pd.Series | None:
    if column not in data.columns:
        return None
    values = pd.to_numeric(data[column], errors="coerce")
    values = values.mask(values == config.SENSOR_ERROR_VALUE)
    values = values.where(np.isfinite(values))
    return values


def available_columns(data: pd.DataFrame, columns: tuple[str, ...]) -> tuple[list[str], list[str]]:
    return ([column for column in columns if column in data.columns], [column for column in columns if column not in data.columns])
