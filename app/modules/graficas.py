"""Gráficas PNG sobrias para los informes locales."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from app.modules.limpieza_datos import numeric_series


def _finish(figure, path: Path, title: str) -> None:
    figure.suptitle(title, fontsize=13, fontweight="bold")
    figure.autofmt_xdate()
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(figure)


def _time_axis(axis) -> None:
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m\n%H:%M"))
    axis.grid(True, alpha=0.25)


def _line_plot(data: pd.DataFrame, columns: list[tuple[str, str, str]], path: Path, title: str, log_columns: set[str] | None = None) -> str | None:
    available = [(column, label, color) for column, label, color in columns if column in data.columns and numeric_series(data, column) is not None and numeric_series(data, column).notna().any()]
    if not available:
        return None
    figure, axis = plt.subplots(figsize=(10, 4.8))
    for column, label, color in available:
        values = numeric_series(data, column)
        if log_columns and column in log_columns:
            values = values.where(values > 0)
        axis.plot(data["_timestamp"], values, label=label, color=color, linewidth=1.2)
    if log_columns and any(column in log_columns for column, _, _ in available):
        positive = [numeric_series(data, column).dropna() for column, _, _ in available if column in log_columns]
        if any((series > 0).any() for series in positive):
            axis.set_yscale("log")
    axis.legend(loc="best")
    _time_axis(axis)
    _finish(figure, path, title)
    return str(path)


def _mode_plot(data: pd.DataFrame, path: Path, title: str) -> str | None:
    if "mode" not in data.columns or data.empty:
        return None
    mapping = {"DIA": 0, "CREPUSCULO": 1, "NOCHE": 2}
    modes = data["mode"].astype(str).str.strip().str.upper().map(mapping)
    if modes.notna().sum() == 0:
        return None
    figure, axis = plt.subplots(figsize=(10, 3.5))
    axis.step(data["_timestamp"], modes, where="post", color="#284b63", linewidth=1.3)
    axis.set_yticks([0, 1, 2], ["DIA", "CREPÚSCULO", "NOCHE"])
    _time_axis(axis)
    _finish(figure, path, title)
    return str(path)


def generate_graphs(data: pd.DataFrame, destination: Path, night_id: str) -> tuple[list[Path], list[str]]:
    """Generate all possible plots; a missing variable never aborts the batch."""
    destination.mkdir(parents=True, exist_ok=True)
    definitions = [
        ("temperatura_humedad.png", "Temperatura exterior y humedad relativa", [("temperatura_ext", "Temperatura exterior (°C)", "#b44a3a"), ("humedad_ext", "Humedad relativa (%)", "#3a78a1")], None),
        ("presion.png", "Presión atmosférica", [("presion_ext", "Presión local (hPa)", "#226f54"), ("pressure_sea_level_hpa", "Nivel del mar (hPa)", "#6b4c9a")], None),
        ("iluminancia.png", "Iluminancia", [("lux", "Iluminancia (lux)", "#b8860b")], {"lux"}),
        ("temperaturas_sistema.png", "Temperaturas del sistema", [("temperatura_int", "Caja (°C)", "#d6672c"), ("cpu_temp", "CPU (°C)", "#6f2dbd")], None),
        ("brillo_nubosidad.png", "Brillo instrumental y cobertura nubosa", [("brillo_medio", "Brillo instrumental", "#245a9c"), ("cobertura_nubes_area_cielo_pct", "Cobertura nubosa por área de cielo (%)", "#6d6875")], None),
    ]
    generated: list[Path] = []
    notes: list[str] = []
    for filename, title, columns, log_columns in definitions:
        try:
            output = _line_plot(data, columns, destination / filename, f"{title} — noche {night_id}", log_columns)
            if output:
                generated.append(Path(output))
            else:
                notes.append(f"Gráfica omitida por columnas o valores ausentes: {filename}")
        except Exception as exc:
            notes.append(f"Error generando {filename}: {exc}")
    try:
        output = _mode_plot(data, destination / "modos_captura.png", f"Modos de captura — noche {night_id}")
        if output:
            generated.append(Path(output))
        else:
            notes.append("Gráfica de modos omitida por columna mode ausente")
    except Exception as exc:
        notes.append(f"Error generando modos_captura.png: {exc}")
    return generated, notes
