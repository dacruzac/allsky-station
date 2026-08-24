"""Diseño final de los informes nocturnos y de ciclo completo."""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import textwrap

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.image as mpimg
import matplotlib.ticker as mticker
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Rectangle
import pandas as pd
from PIL import Image

from app import config
from app.modules.estadisticas import summarize_group
from app.modules.limpieza_datos import numeric_series


UNIR_BLUE = "#0098CD"
INK = "#202020"
MUTED = "#5B6770"
GRID = "#D9E1E5"
TEMPERATURE = "#B44A3A"
HUMIDITY = "#3A78A1"


def _configure_style() -> None:
    plt.rcParams.update(
        {
            # DejaVu Sans viene incluida con Matplotlib tanto en Raspberry como
            # en Windows; evita avisos repetidos cuando Arial no está instalada.
            "font.family": "DejaVu Sans",
            "font.size": 9.5,
            "axes.titleweight": "normal",
            "axes.labelcolor": INK,
            "text.color": INK,
        }
    )


def _title_for(scope: str) -> str:
    return "Informe nocturno" if scope == "nocturno" else "Informe de ciclo completo"


def _page(heading: str, night_id: str, page: int):
    figure = plt.figure(figsize=(8.27, 11.69))
    figure.add_artist(
        Rectangle(
            (0.08, 0.922),
            0.84,
            0.006,
            transform=figure.transFigure,
            color=UNIR_BLUE,
            clip_on=False,
        )
    )
    figure.text(0.08, 0.895, heading, fontsize=17, color=UNIR_BLUE, va="top")
    figure.text(0.08, 0.045, config.STATION_NAME, fontsize=8, color=MUTED)
    figure.text(
        0.92, 0.045, f"{night_id}  |  {page}", fontsize=8, color=MUTED, ha="right"
    )
    return figure


def _opening_page(
    pdf: PdfPages,
    title: str,
    night_id: str,
    data: pd.DataFrame,
    representative: Path | None,
    representative_info: dict[str, str] | None,
    surveillance_metrics: dict[str, object] | None,
    brightness_summary: dict[str, str] | None = None,
) -> None:
    """Start the report with the image and the full statistical summary."""
    figure = _page(title, night_id, 1)
    figure.text(
        0.08, 0.855, f"Ciclo observacional: {night_id}", fontsize=11, color=INK
    )

    if len(data):
        start = data["_timestamp"].min().strftime("%d/%m/%Y %H:%M")
        end = data["_timestamp"].max().strftime("%d/%m/%Y %H:%M")
        figure.text(
            0.08,
            0.818,
            f"Intervalo de datos científicos NOCHE:\n{start} a {end}",
            fontsize=10,
            color=MUTED,
            va="top",
        )
    else:
        figure.text(
            0.08,
            0.818,
            "Intervalo de datos científicos NOCHE:\n"
            "no hay registros en este intervalo",
            fontsize=10,
            color=MUTED,
            va="top",
        )

    _summary_content(
        figure,
        title,
        night_id,
        data,
        surveillance_metrics,
        brightness_summary,
    )

    # The photograph is part of the first-page content, aligned with the header.
    image_axis = figure.add_axes((0.50, 0.565, 0.45, 0.315))
    image_axis.set_facecolor("#F2F5F6")
    if representative and representative.is_file():
        try:
            image_axis.imshow(mpimg.imread(representative))
        except Exception:
            image_axis.text(
                0.5,
                0.5,
                "Imagen no disponible",
                ha="center",
                va="center",
                fontsize=8,
                color=MUTED,
            )
    else:
        image_axis.text(
            0.5,
            0.5,
            "Imagen no disponible",
            ha="center",
            va="center",
            fontsize=8,
            color=MUTED,
        )
    image_axis.set_xticks([])
    image_axis.set_yticks([])
    for spine in image_axis.spines.values():
        spine.set_color(UNIR_BLUE)
        spine.set_linewidth(0.8)
    info = representative_info or {}
    caption_lines: list[str] = []
    timestamp = info.get("timestamp")
    if timestamp:
        try:
            caption_lines.append(
                f"Hora de la imagen: {pd.Timestamp(timestamp).strftime('%H:%M')}"
            )
        except (TypeError, ValueError):
            pass
    image_cloud = info.get("cobertura_imagen_area_cielo_pct")
    if image_cloud:
        try:
            caption_lines.append(
                f"Cobertura nubosa de la imagen: {float(image_cloud):.2f} %"
            )
        except (TypeError, ValueError):
            pass
    if caption_lines:
        figure.text(
            0.50,
            0.55,
            "\n".join(caption_lines),
            fontsize=7.4,
            color=MUTED,
            va="top",
            linespacing=1.3,
        )
    pdf.savefig(figure)
    plt.close(figure)


def _human(value: object, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "No disponible"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _date_text(value: object) -> str:
    if value is None or pd.isna(value):
        return "No disponible"
    return pd.Timestamp(value).strftime("%d/%m/%Y %H:%M")


def _summary_content(
    figure,
    title: str,
    night_id: str,
    data: pd.DataFrame,
    surveillance_metrics: dict[str, object] | None,
    brightness_summary: dict[str, str] | None = None,
) -> None:
    """Place both summary tables on the first report page."""
    summary = summarize_group(data, night_id, title.lower().replace(" ", "_"))
    figure.text(0.08, 0.765, "Resumen", fontsize=11, color=INK)
    surveillance = surveillance_metrics or {}
    expected = surveillance.get("vigilancia_capturas_previstas")
    completed = surveillance.get("vigilancia_capturas_realizadas")
    completeness = surveillance.get("vigilancia_completitud_adquisicion_pct")
    metrics = [
        ("Registros", _human(summary["numero_registros"], 0)),
        ("Inicio efectivo", _date_text(summary["primera_observacion"])),
        ("Fin efectivo", _date_text(summary["ultima_observacion"])),
        (
            "Intervalo entre primer y\núltimo registro",
            f"{_human(summary['duracion_cubierta_min'])} min",
        ),
    ]
    if surveillance_metrics is not None:
        metrics.extend(
            [
                (
                    "Duración astronómica del\nmodo NOCHE (Sol ≤ -15°)",
                    f"{_human(surveillance.get('vigilancia_noche_duracion_h'), 3)} h",
                ),
                ("Capturas previstas", _human(expected, 0)),
                ("Capturas realizadas", _human(completed, 0)),
                ("Completitud de adquisición", f"{_human(completeness, 2)} %"),
            ]
        )
    axis = figure.add_axes((0.08, 0.455, 0.39, 0.30))
    axis.axis("off")
    table = axis.table(
        cellText=[[label, value] for label, value in metrics],
        colWidths=[0.59, 0.41],
        cellLoc="left",
        loc="center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(6.4)
    table.scale(1, 1.38)
    for (row, column), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        cell.PAD = 0.06
        if column == 0:
            cell.set_facecolor("#EEF7FA")
            cell.get_text().set_fontweight("bold")
        else:
            cell.set_facecolor("#FFFFFF")

    variables = [
        ("Temperatura", "temperatura_ext", "°C"),
        ("Humedad relativa", "humedad_ext", "%"),
        ("Cobertura nubosa (área de cielo)", "cobertura_nubes_area_cielo_pct", "%"),
        ("Iluminancia TSL2591", "lux", "lux"),
    ]
    rows = []
    for label, key, unit in variables:
        if key == "lux":
            valid_lux = _valid_lux_series(data).dropna()
            if valid_lux.empty:
                rows.append([label, "No disponible", "-", "-", unit])
            else:
                rows.append(
                    [
                        label,
                        _human(float(valid_lux.mean()), 2),
                        _human(float(valid_lux.min()), 2),
                        _human(float(valid_lux.max()), 2),
                        unit,
                    ]
                )
            continue
        status = summary.get(f"{key}_estado")
        digits = 0 if key in {"wind_speed_kt", "wind_gust_kt"} else 2
        if status == "ok":
            rows.append(
                [
                    label,
                    _human(summary[f"{key}_media"], digits),
                    _human(summary[f"{key}_min"], digits),
                    _human(summary[f"{key}_max"], digits),
                    unit,
                ]
            )
        else:
            rows.append([label, "No disponible", "-", "-", unit])
    if brightness_summary is not None:
        brightness_value = _brightness_value(
            brightness_summary.get("brightness_night_global_moon_excluded")
        )
        if (
            brightness_summary.get("quality_flag_night_global_moon_excluded")
            != "VALID"
        ):
            brightness_value = "No disponible"
        rows.append(
            [
                "Brillo global nocturno",
                brightness_value,
                "-",
                "-",
                "ud.",
            ]
        )
    figure.text(0.08, 0.405, "Variables principales", fontsize=11, color=INK)
    axis = figure.add_axes((0.08, 0.14, 0.84, 0.21))
    axis.axis("off")
    table = axis.table(
        cellText=rows,
        colLabels=["Variable", "Media", "Mínimo", "Máximo", "Unidad"],
        colWidths=[0.34, 0.17, 0.17, 0.17, 0.15],
        cellLoc="left",
        loc="upper center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8.4)
    table.scale(1, 1.55)
    for (row, _), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        cell.PAD = 0.055
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif row % 2:
            cell.set_facecolor("#F7F9FA")


def _style_time_axis(axis) -> None:
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m\n%H:%M"))
    axis.grid(True, axis="both", color=GRID, linewidth=0.6)
    axis.tick_params(labelsize=8)


def _set_data_time_limits(axis, data: pd.DataFrame) -> None:
    """Keep placeholder charts tied to the report's real time interval."""
    if data.empty or "_timestamp" not in data:
        return
    timestamps = data["_timestamp"].dropna()
    if timestamps.empty:
        return
    start, end = timestamps.min(), timestamps.max()
    if start == end:
        axis.set_xlim(start - pd.Timedelta(minutes=1), end + pd.Timedelta(minutes=1))
    else:
        axis.set_xlim(start, end)


def _statistics_table(
    figure,
    data: pd.DataFrame,
    columns: list[tuple[str, str, str, str]],
    bounds: tuple[float, float, float, float] = (0.12, 0.18, 0.74, 0.13),
) -> None:
    """Add the minimum, mean, and maximum of every displayed variable."""
    rows = []
    for column, label, _color, unit in columns:
        values = numeric_series(data, column) if column in data else None
        valid = values.dropna() if values is not None else pd.Series(dtype=float)
        if valid.empty:
            rows.append([label, "No disponible", "-", "-"])
        else:
            digits = 0 if column in {"wind_speed_kt", "wind_gust_kt"} else 2
            rows.append(
                [
                    label,
                    _human(float(valid.min()), digits),
                    _human(float(valid.mean()), digits),
                    _human(float(valid.max()), digits),
                ]
            )
    axis = figure.add_axes(bounds)
    axis.axis("off")
    table = axis.table(
        cellText=rows,
        colLabels=["Variable", "Mínimo", "Media", "Máximo"],
        colWidths=[0.40, 0.20, 0.20, 0.20],
        cellLoc="left",
        loc="center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(7.2)
    table.scale(1, 1.18)
    for (row, _), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.55)
        cell.PAD = 0.05
        if row == 0:
            cell.set_facecolor("#EEF7FA")
            cell.get_text().set_fontweight("bold")
        elif row % 2:
            cell.set_facecolor("#F7F9FA")


def _temperature_humidity_page(
    pdf: PdfPages, night_id: str, data: pd.DataFrame, page: int
) -> None:
    """Combine exterior conditions and pressure in a compact two-chart page."""
    figure = _page("Variables meteorológicas", night_id, page)
    figure.text(0.12, 0.842, "Temperatura y humedad relativa", fontsize=10, color=INK)
    axis = figure.add_axes((0.12, 0.625, 0.74, 0.18))
    humidity_axis = axis.twinx()
    has_data = False
    temperature = (
        numeric_series(data, "temperatura_ext") if "temperatura_ext" in data else None
    )
    humidity = numeric_series(data, "humedad_ext") if "humedad_ext" in data else None
    if temperature is not None and temperature.notna().any():
        axis.plot(
            data["_timestamp"],
            temperature,
            color=TEMPERATURE,
            linewidth=1.3,
            label="Temperatura",
        )
        axis.set_ylabel("Temperatura (°C)", color=TEMPERATURE, fontsize=9)
        axis.tick_params(axis="y", colors=TEMPERATURE)
        has_data = True
    if humidity is not None and humidity.notna().any():
        humidity_axis.plot(
            data["_timestamp"],
            humidity,
            color=HUMIDITY,
            linewidth=1.3,
            label="Humedad relativa",
        )
        humidity_axis.set_ylabel("Humedad relativa (%)", color=HUMIDITY, fontsize=9)
        humidity_axis.tick_params(axis="y", colors=HUMIDITY)
        has_data = True
    if has_data:
        lines = axis.get_lines() + humidity_axis.get_lines()
        axis.legend(
            lines,
            [line.get_label() for line in lines],
            loc="upper left",
            frameon=False,
            fontsize=7,
        )
        axis.margins(y=0.10)
        humidity_axis.margins(y=0.10)
        _style_time_axis(axis)
        figure.text(
            0.12,
            0.812,
            "Escalas independientes: temperatura a la izquierda y humedad relativa a la derecha.",
            fontsize=8,
            color=MUTED,
        )
    else:
        axis.text(
            0.5,
            0.5,
            "No hay datos válidos de temperatura exterior ni humedad relativa.",
            ha="center",
            va="center",
            color=MUTED,
        )
        axis.set_axis_off()
    _statistics_table(
        figure,
        data,
        [
            ("temperatura_ext", "Temperatura (°C)", TEMPERATURE, "°C"),
            ("humedad_ext", "Humedad relativa (%)", HUMIDITY, "%"),
        ],
        bounds=(0.12, 0.545, 0.74, 0.05),
    )

    figure.text(0.12, 0.495, "Presión atmosférica", fontsize=10, color=INK)
    pressure_axis = figure.add_axes((0.12, 0.305, 0.74, 0.18))
    local = numeric_series(data, "presion_ext") if "presion_ext" in data else None
    sea_level = (
        numeric_series(data, "pressure_sea_level_hpa")
        if "pressure_sea_level_hpa" in data
        else None
    )
    pressure_lines = []
    if local is not None and local.notna().any():
        pressure_lines.extend(
            pressure_axis.plot(
                data["_timestamp"],
                local,
                color="#226F54",
                linewidth=1.1,
                label="Presión local",
            )
        )
    if sea_level is not None and sea_level.notna().any():
        pressure_lines.extend(
            pressure_axis.plot(
                data["_timestamp"],
                sea_level,
                color="#6B4C9A",
                linewidth=1.1,
                label="Presión a nivel del mar",
            )
        )
    if pressure_lines:
        pressure_axis.legend(
            pressure_lines,
            [line.get_label() for line in pressure_lines],
            loc="upper left",
            frameon=False,
            fontsize=7,
        )
        pressure_axis.set_ylabel("Presión (hPa)", fontsize=8)
        _set_pressure_limits(pressure_axis, [local, sea_level])
        _style_time_axis(pressure_axis)
    else:
        pressure_axis.text(
            0.5,
            0.5,
            "No hay datos válidos de presión.",
            ha="center",
            va="center",
            color=MUTED,
            transform=pressure_axis.transAxes,
        )
        pressure_axis.set_axis_off()
    _statistics_table(
        figure,
        data,
        [
            ("presion_ext", "Presión local (hPa)", "#226F54", "hPa"),
            (
                "pressure_sea_level_hpa",
                "Presión a nivel del mar (hPa)",
                "#6B4C9A",
                "hPa",
            ),
        ],
        bounds=(0.12, 0.19, 0.74, 0.055),
    )
    pdf.savefig(figure)
    plt.close(figure)


def _pressure_page(pdf: PdfPages, night_id: str, data: pd.DataFrame, page: int) -> None:
    figure = _page("Presión atmosférica", night_id, page)
    axis = figure.add_axes((0.12, 0.40, 0.74, 0.34))
    local = numeric_series(data, "presion_ext") if "presion_ext" in data else None
    sea_level = (
        numeric_series(data, "pressure_sea_level_hpa")
        if "pressure_sea_level_hpa" in data
        else None
    )
    lines = []
    if local is not None and local.notna().any():
        lines.extend(
            axis.plot(
                data["_timestamp"],
                local,
                color="#226F54",
                linewidth=1.3,
                label="Presión local",
            )
        )
    if sea_level is not None and sea_level.notna().any():
        lines.extend(
            axis.plot(
                data["_timestamp"],
                sea_level,
                color="#6B4C9A",
                linewidth=1.3,
                label="Presión a nivel del mar",
            )
        )
    if lines:
        axis.legend(
            lines,
            [line.get_label() for line in lines],
            loc="upper left",
            frameon=False,
            fontsize=8,
        )
        axis.set_ylabel("Presión (hPa)", fontsize=9)
        _set_pressure_limits(axis, [local, sea_level])
        _style_time_axis(axis)
        figure.text(
            0.12,
            0.835,
            "Ambas series se representan con la misma escala vertical.",
            fontsize=9,
            color=MUTED,
        )
    else:
        axis.text(
            0.5,
            0.5,
            "No hay datos válidos de presión.",
            ha="center",
            va="center",
            color=MUTED,
        )
        axis.set_axis_off()
    _statistics_table(
        figure,
        data,
        [
            ("presion_ext", "Presión local (hPa)", "#226F54", "hPa"),
            (
                "pressure_sea_level_hpa",
                "Presión a nivel del mar (hPa)",
                "#6B4C9A",
                "hPa",
            ),
        ],
    )
    pdf.savefig(figure)
    plt.close(figure)


def _set_pressure_limits(axis, series: list[pd.Series | None]) -> None:
    """Use a rounded, readable common pressure scale for both references."""
    valid = [
        item.dropna() for item in series if item is not None and item.notna().any()
    ]
    if not valid:
        return
    minimum = min(float(item.min()) for item in valid)
    maximum = max(float(item.max()) for item in valid)
    span = maximum - minimum
    margin = max(2.5, span * 0.15)
    lower = math.floor((minimum - margin) / 5.0) * 5.0
    upper = math.ceil((maximum + margin) / 5.0) * 5.0
    axis.set_ylim(lower, upper)
    axis.yaxis.set_major_locator(mticker.MultipleLocator(5))


def _set_system_temperature_limits(axis, series: list[pd.Series | None]) -> None:
    """Use one rounded, data-driven scale for all system temperatures."""
    valid = [
        item.dropna() for item in series if item is not None and item.notna().any()
    ]
    if not valid:
        return
    minimum = min(float(item.min()) for item in valid)
    maximum = max(float(item.max()) for item in valid)
    margin = max(1.0, (maximum - minimum) * 0.10)
    lower = math.floor((minimum - margin) / 5.0) * 5.0
    upper = math.ceil((maximum + margin) / 5.0) * 5.0
    if lower == upper:
        lower -= 5.0
        upper += 5.0
    axis.set_ylim(lower, upper)
    axis.yaxis.set_major_locator(mticker.MultipleLocator(5))


def _single_graph_page(
    pdf: PdfPages,
    heading: str,
    night_id: str,
    data: pd.DataFrame,
    columns: list[tuple[str, str, str, str]],
    page: int,
    y_label: str | None = None,
    y_limits: tuple[float, float] | None = None,
    dynamic_common_temperature_scale: bool = False,
    empty_message: str = "No hay datos válidos para esta gráfica.",
) -> None:
    figure = _page(heading, night_id, page)
    axis = figure.add_axes((0.12, 0.40, 0.74, 0.34))
    lines = []
    for column, label, color, _unit in columns:
        values = numeric_series(data, column) if column in data else None
        if values is not None and values.notna().any():
            lines.extend(
                axis.plot(
                    data["_timestamp"], values, label=label, color=color, linewidth=1.2
                )
            )
    if lines:
        axis.legend(loc="best", frameon=False, fontsize=8)
        _style_time_axis(axis)
    else:
        if not data.empty:
            _set_data_time_limits(axis, data)
            _style_time_axis(axis)
        axis.text(
            0.5,
            0.5,
            empty_message,
            ha="center",
            va="center",
            color=MUTED,
            transform=axis.transAxes,
        )
    if y_label:
        axis.set_ylabel(y_label, fontsize=9)
    if y_limits:
        axis.set_ylim(*y_limits)
    if dynamic_common_temperature_scale:
        temperatures = [
            numeric_series(data, column) if column in data else None
            for column, *_ in columns
        ]
        _set_system_temperature_limits(axis, temperatures)
    _statistics_table(figure, data, columns)
    pdf.savefig(figure)
    plt.close(figure)


def _cloud_time_page(
    pdf: PdfPages, night_id: str, data: pd.DataFrame, page: int
) -> None:
    """Serie temporal científica de cobertura nubosa instantánea."""
    figure = _page("Nubosidad", night_id, page)
    figure.text(
        0.12,
        0.845,
        "Cobertura nubosa instantánea ponderada por área angular de cielo.",
        fontsize=9,
        color=MUTED,
    )
    cloud_axis = figure.add_axes((0.12, 0.39, 0.74, 0.36))
    cloud_cover = (
        numeric_series(data, "cobertura_nubes_area_cielo_pct")
        if "cobertura_nubes_area_cielo_pct" in data
        else None
    )
    if cloud_cover is not None and cloud_cover.notna().any():
        cloud_axis.plot(
            data["_timestamp"],
            cloud_cover,
            color="#6D6875",
            linewidth=1.1,
            label="Cobertura nubosa instantánea",
        )
        cloud_axis.legend(loc="upper right", frameon=False, fontsize=8)
        _style_time_axis(cloud_axis)
    else:
        _set_data_time_limits(cloud_axis, data)
        _style_time_axis(cloud_axis)
        cloud_axis.text(
            0.5,
            0.5,
            "No hay registros de cobertura nubosa para este intervalo.",
            ha="center",
            va="center",
            color=MUTED,
            transform=cloud_axis.transAxes,
        )
    cloud_axis.set_ylabel("Cobertura (%)", fontsize=8)
    cloud_axis.set_ylim(0, 100)
    _statistics_table(
        figure,
        data,
        [
            (
                "cobertura_nubes_area_cielo_pct",
                "Cobertura nubosa por área de cielo (%)",
                "#6D6875",
                "%",
            ),
        ],
        bounds=(0.12, 0.22, 0.74, 0.08),
    )
    pdf.savefig(figure)
    plt.close(figure)


def _valid_lux_series(data: pd.DataFrame) -> pd.Series | None:
    """Aceptar únicamente el lux físico válido emitido por el driver TSL2591."""
    values = numeric_series(data, "lux") if "lux" in data else None
    if values is None:
        return None
    values = values.mask(values == config.LIGHT_ERROR_VALUE)
    if "light_status" in data:
        status = data["light_status"].astype("string").str.strip().str.upper()
        values = values.where(status == "OK")
    return values


def _availability_value(
    data: pd.DataFrame,
    columns: tuple[str, ...],
    enabled: bool,
    valid_mask: pd.Series | None = None,
    configuration_known: bool = False,
) -> str:
    if data.empty:
        return "No disponible"
    columns_present = all(column in data for column in columns)
    if not columns_present:
        if configuration_known and not enabled:
            return "No instalado / deshabilitado"
        return "No disponible (CSV antiguo)"
    if valid_mask is None:
        valid_mask = pd.Series(True, index=data.index)
        for column in columns:
            values = numeric_series(data, column)
            valid_mask &= (
                values.notna() & (values != config.SENSOR_ERROR_VALUE)
                if values is not None
                else False
            )
    valid_count = int(valid_mask.fillna(False).sum())
    if valid_count:
        # Los datos observados prevalecen sobre una configuración ausente o no
        # cargada durante una regeneración histórica del informe.
        return f"{100.0 * valid_count / len(data):.1f} %"
    if enabled:
        return "Instalado, sin lecturas válidas"
    if configuration_known:
        return "No instalado / deshabilitado"
    return "Sin datos válidos"


def _configuration_known(*names: str) -> bool:
    """Distinguir una configuración explícita de los valores por defecto locales."""
    return any(name in os.environ for name in names)


def _sensor_availability_rows(data: pd.DataFrame) -> list[list[str]]:
    lux = _valid_lux_series(data)
    lux_mask = lux.notna() if lux is not None else None
    return [
        [
            "BME280 exterior",
            _availability_value(
                data,
                ("temperatura_ext", "humedad_ext", "presion_ext"),
                config.ENABLE_BME280_EXTERNAL,
                configuration_known=_configuration_known(
                    "ESTACION_ALLSKY_ENABLE_BME280_EXTERNAL"
                ),
            ),
        ],
        [
            "BME280 interior",
            _availability_value(
                data,
                ("temperatura_int", "humedad_int", "presion_int"),
                config.ENABLE_BME280_INTERNAL,
                configuration_known=_configuration_known(
                    "ESTACION_ALLSKY_ENABLE_BME280_INTERNAL"
                ),
            ),
        ],
        [
            "TSL2591",
            _availability_value(
                data,
                ("lux",),
                config.ENABLE_TSL2591,
                lux_mask,
                _configuration_known("ESTACION_ALLSKY_ENABLE_TSL2591"),
            ),
        ],
        [
            "Anemómetro",
            _availability_value(
                data,
                ("wind_speed_kt", "wind_gust_kt"),
                config.WIND_SENSOR_ENABLED and config.ANEMOMETER_ENABLED,
                configuration_known=_configuration_known(
                    "ESTACION_ALLSKY_ENABLE_WIND",
                    "ESTACION_ALLSKY_ENABLE_ANEMOMETER",
                ),
            ),
        ],
        [
            "Veleta",
            _availability_value(
                data,
                ("wind_direction_deg",),
                config.WIND_SENSOR_ENABLED and config.WIND_VANE_ENABLED,
                # La veleta está deshabilitada explícitamente en la configuración
                # actual, no mediante un valor por defecto del entorno local.
                configuration_known=True,
            ),
        ],
        [
            "Temperatura CPU",
            _availability_value(
                data,
                ("cpu_temp",),
                config.ENABLE_CPU_TEMPERATURE,
                configuration_known=_configuration_known(
                    "ESTACION_ALLSKY_ENABLE_CPU_TEMPERATURE"
                ),
            ),
        ],
    ]


def _illuminance_availability_page(
    pdf: PdfPages, night_id: str, data: pd.DataFrame, page: int
) -> None:
    """Iluminancia física del TSL2591 y disponibilidad de sensores."""
    figure = _page("Iluminancia TSL2591 y disponibilidad de sensores", night_id, page)
    figure.text(
        0.12,
        0.845,
        "Iluminancia física calculada por el driver del TSL2591. Los errores, "
        "saturaciones y estados no disponibles permanecen como huecos.",
        fontsize=9,
        color=MUTED,
        wrap=True,
    )
    lux = _valid_lux_series(data)
    valid = lux.dropna() if lux is not None else pd.Series(dtype=float)
    if not valid.empty:
        axis = figure.add_axes((0.12, 0.57, 0.74, 0.22))
        axis.plot(
            data["_timestamp"],
            lux,
            color="#A35C00",
            linewidth=1.1,
            label="Iluminancia TSL2591",
        )
        axis.legend(loc="upper right", frameon=False, fontsize=8)
        _style_time_axis(axis)
        axis.set_ylabel("Iluminancia (lux)", fontsize=9)
    else:
        empty_axis = figure.add_axes((0.12, 0.59, 0.74, 0.18))
        empty_axis.axis("off")
        empty_axis.text(
            0.5,
            0.5,
            "Sin datos válidos del TSL2591",
            ha="center",
            va="center",
            color=MUTED,
            fontsize=12,
            transform=empty_axis.transAxes,
        )

    stats_axis = figure.add_axes((0.12, 0.47, 0.74, 0.06))
    stats_axis.axis("off")
    stats = (
        ["Iluminancia TSL2591", f"{valid.min():.4f}", f"{valid.mean():.4f}", f"{valid.max():.4f}"]
        if not valid.empty
        else ["Iluminancia TSL2591", "No disponible", "-", "-"]
    )
    stats_table = stats_axis.table(
        cellText=[stats],
        colLabels=["Variable", "Mínimo", "Media", "Máximo"],
        colWidths=[0.40, 0.20, 0.20, 0.20],
        cellLoc="left",
        loc="center",
    )
    stats_table.auto_set_font_size(False)
    stats_table.set_fontsize(7.5)
    stats_table.scale(1, 1.2)
    for (row, _column), cell in stats_table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.55)
        if row == 0:
            cell.set_facecolor("#EEF7FA")
            cell.get_text().set_fontweight("bold")

    figure.text(0.12, 0.405, "Disponibilidad durante el intervalo", fontsize=10, color=INK)
    availability_axis = figure.add_axes((0.12, 0.16, 0.74, 0.22))
    availability_axis.axis("off")
    availability_table = availability_axis.table(
        cellText=_sensor_availability_rows(data),
        colLabels=["Sensor", "Lecturas válidas"],
        colWidths=[0.46, 0.54],
        cellLoc="left",
        loc="upper center",
    )
    availability_table.auto_set_font_size(False)
    availability_table.set_fontsize(8.3)
    availability_table.scale(1, 1.45)
    for (row, _column), cell in availability_table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif row % 2:
            cell.set_facecolor("#F7F9FA")
    pdf.savefig(figure)
    plt.close(figure)


def _wind_page(pdf: PdfPages, night_id: str, data: pd.DataFrame, page: int) -> None:
    """Show wind and system temperatures together, retaining empty-state charts."""
    figure = _page("Viento y temperaturas del sistema", night_id, page)
    figure.text(0.12, 0.842, "Viento", fontsize=10, color=INK)
    axis = figure.add_axes((0.12, 0.625, 0.74, 0.18))
    direction_axis = None
    speed = numeric_series(data, "wind_speed_kt") if "wind_speed_kt" in data else None
    gust = numeric_series(data, "wind_gust_kt") if "wind_gust_kt" in data else None
    direction = (
        numeric_series(data, "wind_direction_deg")
        if "wind_direction_deg" in data
        else None
    )
    lines = []
    if speed is not None and speed.notna().any():
        lines.extend(
            axis.plot(
                data["_timestamp"],
                speed,
                color="#226F54",
                linewidth=1.2,
                label="Velocidad del viento",
            )
        )
    if gust is not None and gust.notna().any():
        lines.extend(
            axis.plot(
                data["_timestamp"],
                gust,
                color="#D97706",
                linewidth=1.0,
                alpha=0.9,
                label="Racha máxima (3 s)",
            )
        )
    if direction is not None and direction.notna().any():
        direction_axis = axis.twinx()
        lines.extend(
            direction_axis.plot(
                data["_timestamp"],
                direction,
                color="#6B4C9A",
                linewidth=1.2,
                label="Dirección del viento",
            )
        )
    if lines:
        axis.legend(
            lines,
            [line.get_label() for line in lines],
            loc="upper left",
            frameon=False,
            fontsize=7,
        )
    else:
        axis.text(
            0.5,
            0.5,
            "No hay registros de viento para este intervalo.",
            ha="center",
            va="center",
            color=MUTED,
            transform=axis.transAxes,
        )
    axis.set_ylabel("Velocidad (kt)", color="#226F54", fontsize=8)
    axis.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
    if direction_axis is not None:
        direction_axis.set_ylabel("Dirección (°)", color="#6B4C9A", fontsize=8)
        direction_axis.set_ylim(0, 360)
        direction_axis.set_yticks([0, 90, 180, 270, 360])
    if not data.empty:
        _set_data_time_limits(axis, data)
        _style_time_axis(axis)
    _statistics_table(
        figure,
        data,
        [
            ("wind_speed_kt", "Velocidad del viento (kt)", "#226F54", "kt"),
            ("wind_gust_kt", "Racha máxima de 3 s (kt)", "#D97706", "kt"),
            ("wind_direction_deg", "Dirección del viento (°)", "#6B4C9A", "°"),
        ],
        bounds=(0.12, 0.515, 0.74, 0.05),
    )

    figure.text(0.12, 0.465, "Temperaturas del sistema", fontsize=10, color=INK)
    system_axis = figure.add_axes((0.12, 0.275, 0.74, 0.18))
    case_temperature = (
        numeric_series(data, "temperatura_int") if "temperatura_int" in data else None
    )
    cpu_temperature = numeric_series(data, "cpu_temp") if "cpu_temp" in data else None
    system_lines = []
    if case_temperature is not None and case_temperature.notna().any():
        system_lines.extend(
            system_axis.plot(
                data["_timestamp"],
                case_temperature,
                color="#D6672C",
                linewidth=1.1,
                label="Temperatura de caja (°C)",
            )
        )
    if cpu_temperature is not None and cpu_temperature.notna().any():
        system_lines.extend(
            system_axis.plot(
                data["_timestamp"],
                cpu_temperature,
                color="#6F2DBD",
                linewidth=1.1,
                label="Temperatura CPU (°C)",
            )
        )
    if system_lines:
        system_axis.legend(
            system_lines,
            [line.get_label() for line in system_lines],
            loc="upper right",
            frameon=False,
            fontsize=7,
        )
        _set_system_temperature_limits(system_axis, [case_temperature, cpu_temperature])
        _style_time_axis(system_axis)
    else:
        _set_data_time_limits(system_axis, data)
        _style_time_axis(system_axis)
        system_axis.text(
            0.5,
            0.5,
            "No hay registros de temperatura del sistema para este intervalo.",
            ha="center",
            va="center",
            color=MUTED,
            transform=system_axis.transAxes,
        )
    system_axis.set_ylabel("Temperatura (°C)", fontsize=8)
    _statistics_table(
        figure,
        data,
        [
            ("temperatura_int", "Temperatura de caja (°C)", "#D6672C", "°C"),
            ("cpu_temp", "Temperatura CPU (°C)", "#6F2DBD", "°C"),
        ],
        bounds=(0.12, 0.16, 0.74, 0.055),
    )
    pdf.savefig(figure)
    plt.close(figure)


BRIGHTNESS_REPORT_REGIONS = (
    ("north", "N"),
    ("northeast", "NE"),
    ("east", "E"),
    ("southeast", "SE"),
    ("south", "S"),
    ("southwest", "SW"),
    ("west", "W"),
    ("northwest", "NW"),
    ("zenith", "Cenit"),
)


def _brightness_value(value: object) -> str:
    """Format a consolidated brightness value, hiding invalid NaN values."""
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        return "No disponible"
    return f"{parsed:.2f}" if math.isfinite(parsed) else "No disponible"


def _nightly_brightness_page(
    pdf: PdfPages,
    night_id: str,
    summary: dict[str, str] | None,
    brightness_map: Path | None,
    page: int,
    moon_exclusion_affects_night: bool = False,
) -> None:
    """Resumen del único producto científico, calculado con Luna excluida."""
    product = "moon_excluded"
    product_label = "con Luna excluida"
    title = "Brillo instrumental relativo del cielo"
    figure = _page(title, night_id, page)
    figure.text(
        0.08,
        0.855,
        "Producto temporal con píxeles nubosos y región angular lunar excluidos. "
        "Magnitud instrumental relativa (ud.), no fotometría absoluta.",
        fontsize=9,
        color=MUTED,
        wrap=True,
    )

    summary = summary or {}
    global_value = _brightness_value(summary.get(f"brightness_night_global_{product}"))
    global_flag = summary.get(f"quality_flag_night_global_{product}")
    global_status = "VÁLIDO" if global_flag == "VALID" else "INVÁLIDO"
    global_display = (
        f"{global_value} ud." if global_value != "No disponible" else global_value
    )
    figure.text(
        0.08,
        0.805,
        f"Brillo global nocturno {product_label}".strip(),
        fontsize=11,
        color=INK,
    )
    figure.text(
        0.08, 0.775, global_display, fontsize=18, color=UNIR_BLUE, fontweight="bold"
    )
    figure.text(0.08, 0.748, f"Estado global: {global_status}", fontsize=9, color=MUTED)

    rows = []
    row_flags = []
    for key, label in BRIGHTNESS_REPORT_REGIONS:
        flag = summary.get(f"quality_flag_night_{key}_{product}", "INVALID")
        value = _brightness_value(summary.get(f"brightness_night_{key}_{product}"))
        hours = (
            summary.get(f"valid_hours_{key}_{product}", "0") if flag == "VALID" else "0"
        )
        rows.append([label, value, hours])
        row_flags.append(flag)

    figure.text(0.08, 0.710, "Resumen por sector", fontsize=11, color=INK)
    table_axis = figure.add_axes((0.08, 0.50, 0.84, 0.20))
    table_axis.axis("off")
    table = table_axis.table(
        cellText=rows,
        colLabels=["Sector", "Brillo medio (ud.)", "N.º de ventanas válidas"],
        colWidths=[0.22, 0.46, 0.32],
        cellLoc="center",
        loc="upper center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8.0)
    table.scale(1, 1.35)
    for (row, column), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        cell.PAD = 0.04
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif row_flags[row - 1] == "VALID":
            cell.set_facecolor("#F7F9FA" if row % 2 else "#FFFFFF")
        else:
            cell.set_facecolor("#F4F4F4")
            cell.get_text().set_color(MUTED)

    map_is_scientifically_valid = global_flag == "VALID"
    figure.text(
        0.08,
        0.465,
        (
            f"Mapa global nocturno {product_label}"
            if map_is_scientifically_valid
            else "Mapa global nocturno omitido"
        ).strip(),
        fontsize=11,
        color=INK,
    )
    # Más alto que el panel anterior: conserva más resolución efectiva de las
    # etiquetas de sectores y de la leyenda del PNG dentro del informe.
    map_axis = figure.add_axes((0.08, 0.065, 0.84, 0.39))
    map_axis.set_facecolor("#F2F5F6")
    if (
        map_is_scientifically_valid
        and brightness_map is not None
        and brightness_map.is_file()
    ):
        try:
            map_axis.imshow(mpimg.imread(brightness_map))
        except Exception:
            map_axis.text(
                0.5,
                0.5,
                "Estado científico: VÁLIDO\nMapa gráfico no disponible",
                ha="center",
                va="center",
                fontsize=9,
                color=MUTED,
            )
    else:
        map_axis.text(
            0.5,
            0.5,
            (
                "Producto científico INVÁLIDO / NO DISPONIBLE\n"
                "El mapa se omite para evitar una interpretación científica."
                if not map_is_scientifically_valid
                else "Estado científico: VÁLIDO\nMapa gráfico no disponible"
            ),
            ha="center",
            va="center",
            fontsize=9,
            color=MUTED,
        )
    map_axis.set_xticks([])
    map_axis.set_yticks([])
    for spine in map_axis.spines.values():
        spine.set_color(UNIR_BLUE)
        spine.set_linewidth(0.8)
    # Conserva la resolución del PNG de brillo al incrustarlo; con el DPI por
    # defecto las etiquetas de sectores se remuestreaban en exceso.
    pdf.savefig(figure, dpi=220)
    plt.close(figure)


def _nightly_cloud_frequency_page(
    pdf: PdfPages,
    night_id: str,
    summary: dict[str, str] | None,
    cloud_map: Path | None,
    page: int,
) -> None:
    """Resumen espacial de cuántas veces se clasificó nube cada zona."""
    figure = _page("Frecuencia espacial de nubosidad nocturna", night_id, page)
    figure.text(
        0.08,
        0.855,
        "Porcentaje de capturas NOCHE en que cada píxel fue clasificado como nuboso.",
        fontsize=9,
        color=MUTED,
    )
    summary = summary or {}
    global_value = _brightness_value(summary.get("cloudiness_night_global_percent"))
    global_status = (
        "VÁLIDO" if summary.get("quality_flag_night_global") == "VALID" else "INVÁLIDO"
    )
    figure.text(0.08, 0.805, "Nubosidad global nocturna", fontsize=11, color=INK)
    figure.text(
        0.08,
        0.775,
        f"{global_value} %" if global_value != "No disponible" else global_value,
        fontsize=18,
        color=UNIR_BLUE,
        fontweight="bold",
    )
    figure.text(0.08, 0.748, f"Estado global: {global_status}", fontsize=9, color=MUTED)

    rows = []
    row_flags = []
    for key, label in BRIGHTNESS_REPORT_REGIONS:
        flag = summary.get(f"quality_flag_night_{key}", "INVALID")
        value = _brightness_value(summary.get(f"cloudiness_night_{key}_percent"))
        hours = summary.get(f"valid_hours_{key}", "0") if flag == "VALID" else "0"
        rows.append([label, f"{value} %" if value != "No disponible" else value, hours])
        row_flags.append(flag)

    figure.text(0.08, 0.710, "Resumen por sector", fontsize=11, color=INK)
    table_axis = figure.add_axes((0.08, 0.50, 0.84, 0.20))
    table_axis.axis("off")
    table = table_axis.table(
        cellText=rows,
        colLabels=["Sector", "Nubosidad media", "N.º de ventanas válidas"],
        colWidths=[0.22, 0.46, 0.32],
        cellLoc="center",
        loc="upper center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8.0)
    table.scale(1, 1.35)
    for (row, _column), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        cell.PAD = 0.04
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif row_flags[row - 1] == "VALID":
            cell.set_facecolor("#F7F9FA" if row % 2 else "#FFFFFF")
        else:
            cell.set_facecolor("#F4F4F4")
            cell.get_text().set_color(MUTED)

    map_is_scientifically_valid = summary.get("quality_flag_night_global") == "VALID"
    figure.text(
        0.08,
        0.465,
        "Mapa global nocturno" if map_is_scientifically_valid else "Mapa global nocturno omitido",
        fontsize=11,
        color=INK,
    )
    map_axis = figure.add_axes((0.08, 0.065, 0.84, 0.39))
    map_axis.set_facecolor("#F2F5F6")
    if map_is_scientifically_valid and cloud_map is not None and cloud_map.is_file():
        try:
            map_axis.imshow(mpimg.imread(cloud_map))
        except Exception:
            map_axis.text(
                0.5,
                0.5,
                "Estado científico: VÁLIDO\nMapa gráfico no disponible",
                ha="center",
                va="center",
                fontsize=9,
                color=MUTED,
            )
    else:
        map_axis.text(
            0.5,
            0.5,
            (
                "Producto científico INVÁLIDO / NO DISPONIBLE\n"
                "El mapa se omite para evitar una interpretación científica."
                if not map_is_scientifically_valid
                else "Estado científico: VÁLIDO\nMapa gráfico no disponible"
            ),
            ha="center",
            va="center",
            fontsize=9,
            color=MUTED,
        )
    map_axis.set_xticks([])
    map_axis.set_yticks([])
    for spine in map_axis.spines.values():
        spine.set_color(UNIR_BLUE)
        spine.set_linewidth(0.8)
    pdf.savefig(figure, dpi=220)
    plt.close(figure)


def _candidate_state_text(value: object) -> str:
    return {
        "COMPLETED": "COMPLETADO",
        "PENDING": "PENDIENTE",
        "ERROR": "ERROR / NO DISPONIBLE",
        "DISABLED": "DESHABILITADO",
    }.get(str(value), "NO DISPONIBLE")


def _candidate_value(value: object) -> str:
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return "-"


def _candidate_type_text(value: object) -> str:
    """Traducir los identificadores internos solo para el texto del informe."""
    return {
        "photographic_candidate": "Detección fotográfica",
        "transient_trace": "Traza rápida detectada",
        "slow_moving_point": "Objeto móvil detectado",
    }.get(str(value), "Detección sin tipo disponible")


def _selected_candidate_images(
    summary: dict[str, object] | None,
) -> tuple[list[dict[str, object]], int]:
    """Devolver todos los productos visuales disponibles, sin muestreo."""
    raw_items = (summary or {}).get("candidate_images") or []
    items = [
        item
        for item in raw_items
        if isinstance(item, dict)
        and Path(str(item.get("image_path", ""))).is_file()
    ]
    total = len(items)
    return items, total


def _candidate_page(
    pdf: PdfPages,
    night_id: str,
    summary: dict[str, object] | None,
    page: int,
) -> None:
    figure = _page("Detecciones automáticas", night_id, page)
    summary = summary or {}
    image_state = summary.get("image_state")
    video_state = summary.get("video_state")
    rows = [
        ["Detecciones fotográficas", _candidate_value(summary.get("image_count")), _candidate_state_text(image_state)],
        ["Trazas rápidas detectadas", _candidate_value(summary.get("video_transient_trace_count")), _candidate_state_text(video_state)],
        ["Objetos móviles detectados", _candidate_value(summary.get("video_slow_moving_point_count")), _candidate_state_text(video_state)],
    ]
    total = summary.get("total_count")
    if total is None:
        partial = int(summary.get("known_partial_count") or 0)
        total_value = f"Parcial: {partial}" if partial else "-"
        total_state = "PENDIENTE" if "PENDING" in {image_state, video_state} else "NO DISPONIBLE"
    else:
        total_value = _candidate_value(total)
        total_state = "COMPLETADO"
    rows.append(["Total de detecciones", total_value, total_state])
    figure.text(
        0.10,
        0.835,
        "Detecciones automáticas. La clasificación indica el tipo de señal "
        "identificado por el algoritmo y no implica una identificación física "
        "definitiva del objeto.",
        fontsize=9,
        color=MUTED,
        wrap=True,
    )
    figure.text(
        0.10,
        0.792,
        "Las detecciones de vídeo pueden pertenecer al intervalo operativo de "
        "vídeo, que puede comenzar antes del modo NOCHE.",
        fontsize=8.5,
        color=MUTED,
        wrap=True,
    )
    axis = figure.add_axes((0.10, 0.53, 0.80, 0.20))
    axis.axis("off")
    table = axis.table(
        cellText=rows,
        colLabels=["Producto", "Número", "Estado"],
        colWidths=[0.50, 0.18, 0.32],
        cellLoc="left",
        loc="upper center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.7)
    for (row, _column), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif row % 2:
            cell.set_facecolor("#F7F9FA")
    _images, total_images = _selected_candidate_images(summary)
    if total_images:
        figure.text(
            0.10,
            0.47,
            f"Productos visuales disponibles: {total_images}. "
            "Todos se muestran en las páginas siguientes.",
            fontsize=9,
            color=MUTED,
        )
    else:
        figure.text(
            0.10,
            0.42,
            "No hay productos visuales de detecciones para este ciclo.",
            fontsize=9,
            color=MUTED,
        )
    pdf.savefig(figure)
    plt.close(figure)


def _candidate_image_for_report(
    item: dict[str, object],
    max_size: tuple[int, int] = (1200, 600),
):
    """Preparar una copia reducida en memoria sin alterar el debug original."""
    with Image.open(Path(str(item["image_path"]))) as source:
        image = source.convert("RGB")
        if str(item.get("event_type")) in {"transient_trace", "slow_moving_point"}:
            width, height = image.size
            crop = max(1, int(round(height * 0.055)))
            if height - crop > 10:
                image = image.crop((0, crop, width, height))
        image.thumbnail(max_size, Image.Resampling.LANCZOS)
        return image.copy()


def _draw_candidate_panel(
    figure,
    item: dict[str, object],
    bounds: tuple[float, float, float, float],
) -> None:
    x, y, _width, _height = bounds
    image_axis = figure.add_axes(bounds)
    image_axis.set_facecolor("#F2F5F6")
    try:
        image_axis.imshow(_candidate_image_for_report(item))
    except Exception:
        image_axis.text(
            0.5,
            0.5,
            "Imagen de detección no disponible",
            ha="center",
            va="center",
            color=MUTED,
            fontsize=8,
        )
    image_axis.set_xticks([])
    image_axis.set_yticks([])
    for spine in image_axis.spines.values():
        spine.set_color(GRID)
        spine.set_linewidth(0.7)
    try:
        time_text = pd.Timestamp(item.get("timestamp")).strftime("%H:%M:%S")
    except (TypeError, ValueError):
        time_text = "Hora no disponible"
    figure.text(
        x,
        y - 0.018,
        f"{time_text} - {_candidate_type_text(item.get('event_type'))}",
        fontsize=7.4,
        color=INK,
        va="top",
    )


def _candidate_gallery_pages(
    pdf: PdfPages,
    night_id: str,
    summary: dict[str, object] | None,
    start_page: int,
) -> int:
    """Mostrar todos los productos, hasta tres por página y sin muestreo."""
    images, _total = _selected_candidate_images(summary)
    if not images:
        return start_page
    groups = (
        ("photographic_candidate", "Detecciones fotográficas"),
        ("transient_trace", "Trazas rápidas detectadas"),
        ("slow_moving_point", "Objetos móviles detectados"),
    )
    page = start_page
    for event_type, heading in groups:
        group = [item for item in images if str(item.get("event_type")) == event_type]
        chunks = [group[index : index + 3] for index in range(0, len(group), 3)]
        for page_offset, items in enumerate(chunks):
            title = (
                f"{heading} ({page_offset + 1}/{len(chunks)})"
                if len(chunks) > 1
                else heading
            )
            figure = _page(title, night_id, page)
            figure.text(
                0.08,
                0.85,
                f"Se muestran todas las detecciones de este tipo: {len(group)}.",
                fontsize=8.5,
                color=MUTED,
            )
            bounds_by_count = {
                1: [(0.08, 0.16, 0.84, 0.63)],
                2: [(0.08, 0.49, 0.84, 0.29), (0.08, 0.14, 0.84, 0.29)],
                3: [
                    (0.08, 0.60, 0.84, 0.19),
                    (0.08, 0.36, 0.84, 0.19),
                    (0.08, 0.12, 0.84, 0.19),
                ],
            }
            for item, bounds in zip(items, bounds_by_count[len(items)]):
                _draw_candidate_panel(figure, item, bounds)
            pdf.savefig(figure, dpi=170)
            plt.close(figure)
            page += 1
    unknown = [
        item
        for item in images
        if str(item.get("event_type")) not in {key for key, _heading in groups}
    ]
    chunks = [unknown[index : index + 3] for index in range(0, len(unknown), 3)]
    for page_offset, items in enumerate(chunks):
        title = (
            f"Detecciones automáticas ({page_offset + 1}/{len(chunks)})"
            if len(chunks) > 1
            else "Detecciones automáticas"
        )
        figure = _page(title, night_id, page)
        bounds_by_count = {
            1: [(0.08, 0.16, 0.84, 0.63)],
            2: [(0.08, 0.49, 0.84, 0.29), (0.08, 0.14, 0.84, 0.29)],
            3: [
                (0.08, 0.60, 0.84, 0.19),
                (0.08, 0.36, 0.84, 0.19),
                (0.08, 0.12, 0.84, 0.19),
            ],
        }
        for item, bounds in zip(items, bounds_by_count[len(items)]):
            _draw_candidate_panel(figure, item, bounds)
        pdf.savefig(figure, dpi=170)
        plt.close(figure)
        page += 1
    return page


def _safe_incident(value: object) -> str | None:
    text = str(value).strip()
    if not text or "{" in text or "}" in text:
        return None
    if re.search(r"[A-Za-z]:[\\/]|(?:^|\s)/(?:home|Users|var|tmp)/", text):
        filenames = re.findall(r"[^\\/:\s]+\.(?:csv|json|jpg|jpeg|png|mp4|txt)", text, flags=re.IGNORECASE)
        return f"Incidencia relacionada con el archivo {filenames[-1]}" if filenames else None
    return text


def _trace_percent(value: object) -> str:
    try:
        parsed = float(str(value))
    except (TypeError, ValueError):
        return "No disponible"
    return f"{parsed:.2f} %" if math.isfinite(parsed) else "No disponible"


def _traceability_page(
    pdf: PdfPages,
    night_id: str,
    used_csvs: list[str],
    incidents: list[str],
    page: int,
    representative: Path | None = None,
    representative_info: dict[str, str] | None = None,
    brightness_summary: dict[str, str] | None = None,
    brightness_map: Path | None = None,
    cloud_summary: dict[str, str] | None = None,
    cloud_map: Path | None = None,
    candidate_summary: dict[str, object] | None = None,
) -> None:
    figure = _page("Trazabilidad", night_id, page)
    info = representative_info or {}
    image_time = "No disponible"
    if info.get("timestamp"):
        try:
            image_time = pd.Timestamp(info["timestamp"]).strftime("%d/%m/%Y %H:%M")
        except (TypeError, ValueError):
            pass
    brightness_flag = (brightness_summary or {}).get("quality_flag_night_global_moon_excluded")
    cloud_flag = (cloud_summary or {}).get("quality_flag_night_global")
    brightness_scientific = brightness_flag == "VALID"
    cloud_scientific = cloud_flag == "VALID"
    brightness_map_available = bool(
        brightness_map is not None and brightness_map.is_file()
    )
    cloud_map_available = bool(cloud_map is not None and cloud_map.is_file())
    candidates = candidate_summary or {}
    lines = [
        "Ficheros fuente:",
        *[f"- {Path(path).name}" for path in used_csvs],
        "",
        "Imagen representativa:",
        f"- Fichero: {representative.name if representative else 'No disponible'}",
        f"- Hora: {image_time}",
        f"- Criterio: {info.get('criterio', 'No disponible')}",
        f"- Nubosidad media nocturna: {_trace_percent(info.get('cobertura_media_area_cielo_pct'))}",
        f"- Nubosidad de la imagen: {_trace_percent(info.get('cobertura_imagen_area_cielo_pct'))}",
        "",
        "Estado de productos:",
        "- Brillo instrumental relativo del cielo: "
        + (
            "Estado científico VÁLIDO · mapa gráfico "
            + ("disponible" if brightness_map_available else "no disponible")
            if brightness_scientific
            else "Estado científico INVÁLIDO / NO DISPONIBLE · mapa gráfico omitido"
        ),
        "- Frecuencia espacial de nubosidad nocturna: "
        + (
            "Estado científico VÁLIDO · mapa gráfico "
            + ("disponible" if cloud_map_available else "no disponible")
            if cloud_scientific
            else "Estado científico INVÁLIDO / NO DISPONIBLE · mapa gráfico omitido"
        ),
        f"- Detector fotográfico: {_candidate_state_text(candidates.get('image_state'))}",
        f"- Detector de vídeo: {_candidate_state_text(candidates.get('video_state'))}",
        "",
        "Incidencias útiles:",
    ]
    safe_incidents = [item for item in (_safe_incident(value) for value in incidents) if item]
    lines.extend(f"- {item}" for item in safe_incidents)
    if not safe_incidents:
        lines.append("- Ninguna")
    wrapped = []
    for line in lines:
        wrapped.extend(textwrap.wrap(line, width=94, subsequent_indent="  ") or [""])
    figure.text(
        0.08,
        0.84,
        "\n".join(wrapped),
        fontsize=9,
        color=INK,
        va="top",
        linespacing=1.45,
    )
    pdf.savefig(figure)
    plt.close(figure)


def _surveillance_page(
    pdf: PdfPages,
    night_id: str,
    metrics: dict[str, object] | None,
    page: int,
) -> None:
    figure = _page("Tiempo efectivo de vigilancia", night_id, page)
    metrics = metrics or {}
    total_h = metrics.get("vigilancia_noche_duracion_h")
    figure.text(
        0.08,
        0.84,
        "Distribución del modo NOCHE entre exposición fotográfica, vídeo y "
        "tiempo sin adquisición. Los solapes se cuentan una sola vez.",
        fontsize=10,
        color=MUTED,
        va="top",
        wrap=True,
    )
    rows = [
        ["Duración astronómica del modo NOCHE", _human(total_h, 3), "h"],
        [
            "Exposición en fotos",
            _human(metrics.get("vigilancia_fotos_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_fotos_pct'), 3)} %)",
        ],
        [
            "Grabación en vídeo",
            _human(metrics.get("vigilancia_video_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_video_pct'), 3)} %)",
        ],
        [
            "Vigilancia total (unión temporal)",
            _human(metrics.get("vigilancia_total_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_total_pct'), 3)} %)",
        ],
        [
            "Tiempo sin adquisición",
            _human(metrics.get("vigilancia_sin_captura_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_sin_captura_pct'), 3)} %)",
        ],
    ]
    axis = figure.add_axes((0.08, 0.55, 0.84, 0.20))
    axis.axis("off")
    table = axis.table(
        cellText=rows,
        colLabels=["Magnitud", "Tiempo", "Unidad / porcentaje"],
        colWidths=[0.48, 0.20, 0.32],
        cellLoc="left",
        loc="upper center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.65)
    for (row, _), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")

    loss_rows = [
        [
            f"Nubosidad superior al umbral ({config.METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT:g} %)",
            _human(metrics.get("vigilancia_perdida_nubosidad_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_perdida_nubosidad_pct'), 3)} %)",
        ],
        [
            "Cambios de modo y márgenes de seguridad",
            _human(metrics.get("vigilancia_perdida_cambios_margen_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_perdida_cambios_margen_pct'), 3)} %)",
        ],
        [
            "Errores de vídeo",
            _human(metrics.get("vigilancia_perdida_error_video_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_perdida_error_video_pct'), 3)} %)",
        ],
        [
            "Otros huecos / sin diagnóstico",
            _human(metrics.get("vigilancia_perdida_otros_s"), 1),
            f"s  ({_human(metrics.get('vigilancia_perdida_otros_pct'), 3)} %)",
        ],
    ]
    loss_axis = figure.add_axes((0.08, 0.24, 0.84, 0.23))
    loss_axis.axis("off")
    loss_table = loss_axis.table(
        cellText=loss_rows,
        colLabels=["Causa del tiempo sin adquisición", "Tiempo", "Unidad / porcentaje"],
        colWidths=[0.56, 0.18, 0.26],
        cellLoc="left",
        loc="upper center",
    )
    loss_table.auto_set_font_size(False)
    loss_table.set_fontsize(8.5)
    loss_table.scale(1, 1.45)
    for (row, _), cell in loss_table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_linewidth(0.6)
        if row == 0:
            cell.set_facecolor(UNIR_BLUE)
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
    figure.text(
        0.08,
        0.205,
        "La suspensión de la grabación por nubosidad responde a un criterio "
        "operativo; los errores de vídeo son pérdidas técnicas y los huecos sin "
        "diagnóstico corresponden a pérdidas no explicadas.",
        fontsize=8.2,
        color=MUTED,
        va="top",
        wrap=True,
    )
    method = metrics.get("vigilancia_metodo", "No disponible")
    sources = metrics.get("vigilancia_fuentes_video", "ninguna")
    figure.text(
        0.08,
        0.145,
        f"Método del denominador: {method}\n"
        f"Diagnósticos de vídeo utilizados: {sources}\n"
        f"Fotos sin exposición válida: "
        f"{metrics.get('vigilancia_fotos_sin_exposicion_valida', 'N/D')}",
        fontsize=9,
        color=MUTED,
        va="top",
        linespacing=1.5,
    )
    pdf.savefig(figure)
    plt.close(figure)


def create_report(
    destination: Path,
    night_id: str,
    data: pd.DataFrame,
    scope: str,
    representative_image: Path | None,
    representative_image_info: dict[str, str] | None,
    used_csvs: list[str],
    incidents: list[str],
    brightness_summary: dict[str, str] | None = None,
    brightness_map: Path | None = None,
    brightness_moon_exclusion_affects_night: bool = False,
    cloud_frequency_summary: dict[str, str] | None = None,
    cloud_frequency_map: Path | None = None,
    surveillance_metrics: dict[str, object] | None = None,
    candidate_summary: dict[str, object] | None = None,
) -> None:
    """Create a review-only report. ``scope`` is ``nocturno`` or ``ciclo_completo``."""
    _configure_style()
    destination.parent.mkdir(parents=True, exist_ok=True)
    title = _title_for(scope)
    with PdfPages(destination) as pdf:
        _opening_page(
            pdf,
            title,
            night_id,
            data,
            representative_image,
            representative_image_info,
            surveillance_metrics,
            (brightness_summary or {}) if scope == "nocturno" else None,
        )
        if scope == "nocturno":
            _surveillance_page(pdf, night_id, surveillance_metrics, 2)
            _cloud_time_page(pdf, night_id, data, 3)
            _nightly_cloud_frequency_page(
                pdf,
                night_id,
                cloud_frequency_summary,
                cloud_frequency_map,
                4,
            )
            _nightly_brightness_page(
                pdf,
                night_id,
                brightness_summary,
                brightness_map,
                5,
                brightness_moon_exclusion_affects_night,
            )
            _temperature_humidity_page(pdf, night_id, data, 6)
            _illuminance_availability_page(pdf, night_id, data, 7)
            _wind_page(pdf, night_id, data, 8)
            show_candidates = bool(
                candidate_summary
                and (
                    candidate_summary.get("has_candidate_products")
                    or candidate_summary.get("image_state") != "DISABLED"
                    or candidate_summary.get("video_state") != "DISABLED"
                )
            )
            traceability_page = 9
            if show_candidates:
                _candidate_page(pdf, night_id, candidate_summary, 9)
                traceability_page = _candidate_gallery_pages(
                    pdf,
                    night_id,
                    candidate_summary,
                    10,
                )
            _traceability_page(
                pdf,
                night_id,
                used_csvs,
                incidents,
                traceability_page,
                representative=representative_image,
                representative_info=representative_image_info,
                brightness_summary=brightness_summary,
                brightness_map=brightness_map,
                cloud_summary=cloud_frequency_summary,
                cloud_map=cloud_frequency_map,
                candidate_summary=candidate_summary,
            )
        else:
            _temperature_humidity_page(pdf, night_id, data, 2)
            _cloud_time_page(pdf, night_id, data, 3)
            _wind_page(pdf, night_id, data, 4)
            _traceability_page(
                pdf,
                night_id,
                used_csvs,
                incidents,
                5,
                representative=representative_image,
                representative_info=representative_image_info,
            )
