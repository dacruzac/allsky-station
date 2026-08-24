"""Estadísticos reproducibles del ciclo completo y del modo NOCHE."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from app.modules.limpieza_datos import numeric_series
from app.modules.noches import night_window


STAT_VARIABLES = {
    "temperatura_ext": "temperatura exterior (°C)",
    "humedad_ext": "humedad relativa (%)",
    "presion_ext": "presión local (hPa)",
    "pressure_sea_level_hpa": "presión al nivel del mar (hPa)",
    "lux": "iluminancia (lux)",
    "temperatura_int": "temperatura de caja (°C)",
    "cpu_temp": "temperatura CPU (°C)",
    "brillo_medio": "brillo instrumental",
    "cobertura_nubes_area_cielo_pct": "cobertura nubosa por área de cielo (%)",
    "wind_speed_kt": "velocidad media del viento (kt)",
    "wind_gust_kt": "racha máxima de 3 s (kt)",
}


def _normalized_modes(data: pd.DataFrame) -> pd.Series:
    """Return a mode series aligned with ``data``, even for old CSV layouts."""
    if "mode" not in data.columns:
        return pd.Series("", index=data.index, dtype="string")
    return data["mode"].astype("string").str.strip().str.upper()


def _variable_summary(data: pd.DataFrame, column: str) -> dict[str, object]:
    values = numeric_series(data, column)
    if values is None:
        return {"status": "ausente", "mean": None, "min": None, "max": None, "valid": 0}
    valid = values.dropna()
    if valid.empty:
        return {"status": "sin valores válidos", "mean": None, "min": None, "max": None, "valid": 0}
    return {
        "status": "ok",
        "mean": round(float(valid.mean()), 4),
        "min": round(float(valid.min()), 4),
        "max": round(float(valid.max()), 4),
        "valid": int(valid.size),
    }


def summarize_group(data: pd.DataFrame, night_id: str, label: str) -> dict[str, object]:
    start, end = night_window(night_id)
    observations = int(len(data))
    image_count = int(data["imagen"].replace("", pd.NA).dropna().nunique()) if "imagen" in data else 0
    source_rows = int(data.attrs.get("source_rows", observations))
    invalid_rows = int(data.attrs.get("invalid_timestamp_rows", 0))
    valid_images = int(data["imagen"].replace("", pd.NA).dropna().astype(str).str.strip().replace("", pd.NA).dropna().nunique()) if "imagen" in data else 0
    result: dict[str, object] = {
        "grupo": label,
        "fecha_identificadora": night_id,
        "inicio_ciclo": start.isoformat(),
        "final_ciclo": end.isoformat(),
        "primera_observacion": data["_timestamp"].min().isoformat() if observations else None,
        "ultima_observacion": data["_timestamp"].max().isoformat() if observations else None,
        "duracion_cubierta_min": round((data["_timestamp"].max() - data["_timestamp"].min()).total_seconds() / 60, 2) if observations > 1 else 0,
        "numero_registros": observations,
        "numero_registros_validos": observations,
        "porcentaje_registros_invalidos": round(100 * invalid_rows / source_rows, 2) if source_rows else 0.0,
        "numero_imagenes": image_count,
        "numero_imagenes_validas": valid_images,
    }
    modes = _normalized_modes(data)
    for mode in ("DIA", "CREPUSCULO", "NOCHE"):
        result[f"registros_{mode.lower()}"] = int((modes == mode).sum())
    missing: list[str] = []
    for column in STAT_VARIABLES:
        values = _variable_summary(data, column)
        result[f"{column}_estado"] = values["status"]
        result[f"{column}_media"] = values["mean"]
        result[f"{column}_min"] = values["min"]
        result[f"{column}_max"] = values["max"]
        result[f"{column}_validos"] = values["valid"]
        if values["status"] != "ok":
            missing.append(column)
    result["variables_ausentes"] = ", ".join(missing) if missing else "ninguna"
    return result


def summarize_night(data: pd.DataFrame, night_id: str, incidents: list[str] | None = None) -> dict[str, dict[str, object]]:
    incidents = incidents or []
    full = summarize_group(data, night_id, "ciclo_completo")
    night_only = data.loc[_normalized_modes(data) == "NOCHE"].copy()
    night = summarize_group(night_only, night_id, "modo_noche")
    full["incidencias"] = " | ".join(incidents) if incidents else "ninguna"
    night["incidencias"] = full["incidencias"]
    return {"ciclo_completo": full, "modo_noche": night}


def summary_frame(summary: dict[str, dict[str, object]]) -> pd.DataFrame:
    return pd.DataFrame(summary.values())


def summary_text(summary: dict[str, dict[str, object]], used_csvs: list[str]) -> str:
    lines = ["RESUMEN DE NOCHE", f"Generado: {datetime.now().isoformat(timespec='seconds')}", ""]
    for group, values in summary.items():
        lines.append(group.upper())
        for key, value in values.items():
            lines.append(f"{key}: {value if value is not None else 'no disponible'}")
        lines.append("")
    lines.append("CSV originales utilizados:")
    lines.extend(f"- {path}" for path in used_csvs)
    return "\n".join(lines) + "\n"
