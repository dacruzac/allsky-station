from __future__ import annotations

import csv
from datetime import datetime, timedelta
import inspect

import matplotlib.pyplot as plt
import pandas as pd
from PIL import Image
import pytest

from app import config
from app.modules import informe_pdf_design as design
from app.generar_productos_noche import SCOPE_NIGHT, _paths_for_scope
from app.modules.candidatos import COMPLETED, ERROR, PENDING, read_candidate_summary
from app.modules.informe_pdf_design import (
    _candidate_gallery_pages,
    _candidate_image_for_report,
    _candidate_page,
    _candidate_type_text,
    _cloud_time_page,
    _illuminance_availability_page,
    _nightly_brightness_page,
    _nightly_cloud_frequency_page,
    _opening_page,
    _safe_incident,
    _selected_candidate_images,
    _sensor_availability_rows,
    _surveillance_page,
    _traceability_page,
    _valid_lux_series,
    _wind_page,
)
from app.modules.noches import NightPaths


class _PdfCapture:
    def __init__(self) -> None:
        self.figure = None
        self.figures = []

    def savefig(self, figure, **_kwargs) -> None:
        self.figure = figure
        self.figures.append(figure)


def test_nightly_report_uses_single_canonical_filename() -> None:
    report, _summary_csv, _summary_txt = _paths_for_scope(
        "2030-01-16", SCOPE_NIGHT
    )
    assert report.name == "informe_nocturno_2030-01-16.pdf"


def _wind_data(direction) -> pd.DataFrame:
    start = datetime(2030, 1, 11, 22, 0)
    return pd.DataFrame(
        {
            "_timestamp": [start, start + timedelta(minutes=2)],
            "wind_speed_kt": [1, 2],
            "wind_gust_kt": [2, 3],
            "wind_direction_deg": direction,
            "temperatura_int": [24.0, 24.2],
            "cpu_temp": [48.0, 49.0],
        }
    )


def test_tsl2591_only_uses_physical_lux_with_ok_status() -> None:
    data = pd.DataFrame(
        {
            "lux": [0.0, 2.0, -1.0, 4.0],
            "light_status": ["OK", "SATURATED", "OK", "READ_ERROR"],
        }
    )

    values = _valid_lux_series(data)

    assert values is not None
    assert values.iloc[0] == 0.0
    assert values.iloc[1:].isna().all()


def test_tsl2591_absent_column_is_supported() -> None:
    assert _valid_lux_series(pd.DataFrame({"timestamp": ["x"]})) is None


def test_tsl2591_without_valid_values_has_no_empty_numeric_axis() -> None:
    pdf = _PdfCapture()
    data = pd.DataFrame(
        {
            "_timestamp": [datetime(2030, 1, 11, 22, 0)],
            "lux": [-1.0],
            "light_status": ["NOT_AVAILABLE"],
        }
    )

    _illuminance_availability_page(pdf, "2030-01-11", data, 1)

    assert pdf.figure is not None
    assert "Iluminancia (lux)" not in {axis.get_ylabel() for axis in pdf.figure.axes}
    assert any(
        text.get_text() == "Sin datos válidos del TSL2591"
        for axis in pdf.figure.axes
        for text in axis.texts
    )
    plt.close(pdf.figure)


def test_sensor_data_prevents_false_disabled_status(monkeypatch) -> None:
    monkeypatch.setattr(config, "ENABLE_BME280_EXTERNAL", False)
    monkeypatch.setattr(config, "ENABLE_TSL2591", False)
    data = pd.DataFrame(
        {
            "temperatura_ext": [20.0, 21.0],
            "humedad_ext": [60.0, 61.0],
            "presion_ext": [1000.0, 1001.0],
            "lux": [0.15, 0.20],
            "light_status": ["OK", "OK"],
        }
    )

    rows = dict(_sensor_availability_rows(data))

    assert rows["BME280 exterior"] == "100.0 %"
    assert rows["TSL2591"] == "100.0 %"
    assert rows["TSL2591"] != "No instalado / deshabilitado"


def test_enabled_sensor_without_valid_readings_is_distinguished(monkeypatch) -> None:
    monkeypatch.setattr(config, "ENABLE_TSL2591", True)
    data = pd.DataFrame(
        {"lux": [-1.0, -1.0], "light_status": ["READ_ERROR", "NOT_AVAILABLE"]}
    )

    rows = dict(_sensor_availability_rows(data))

    assert rows["TSL2591"] == "Instalado, sin lecturas válidas"


def test_historical_sensor_without_data_is_not_guessed_as_disabled(monkeypatch) -> None:
    monkeypatch.setattr(config, "ENABLE_TSL2591", False)
    monkeypatch.delenv("ESTACION_ALLSKY_ENABLE_TSL2591", raising=False)
    data = pd.DataFrame(
        {"lux": [None, None], "light_status": ["NOT_AVAILABLE", "NOT_AVAILABLE"]}
    )

    rows = dict(_sensor_availability_rows(data))

    assert rows["TSL2591"] == "Sin datos válidos"


def test_explicitly_disabled_sensor_remains_disabled(monkeypatch) -> None:
    monkeypatch.setattr(config, "ENABLE_TSL2591", False)
    monkeypatch.setenv("ESTACION_ALLSKY_ENABLE_TSL2591", "false")
    data = pd.DataFrame(
        {"lux": [None], "light_status": ["NOT_AVAILABLE"]}
    )

    rows = dict(_sensor_availability_rows(data))

    assert rows["TSL2591"] == "No instalado / deshabilitado"


def test_wind_without_direction_does_not_create_direction_axis() -> None:
    pdf = _PdfCapture()
    _wind_page(pdf, "2030-01-11", _wind_data([-999, -999]), 1)
    assert pdf.figure is not None
    assert "Dirección (°)" not in {axis.get_ylabel() for axis in pdf.figure.axes}
    plt.close(pdf.figure)


def test_wind_with_direction_creates_direction_axis() -> None:
    pdf = _PdfCapture()
    _wind_page(pdf, "2030-01-11", _wind_data([90, 180]), 1)
    assert pdf.figure is not None
    assert "Dirección (°)" in {axis.get_ylabel() for axis in pdf.figure.axes}
    plt.close(pdf.figure)


def test_traceability_rejects_absolute_paths_and_python_dicts() -> None:
    assert _safe_incident(r"CSV no encontrado: C:\\Users\\Usuario\\datos.csv") == "Incidencia relacionada con el archivo datos.csv"
    assert _safe_incident("{'ruta_original': 'C:\\\\Users\\\\Usuario\\\\foto.jpg'}") is None


def test_candidate_states_distinguish_completed_zero_and_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "METEOR_DETECTION_ENABLED", True)
    monkeypatch.setattr(config, "METEOR_VIDEO_DETECTION_ENABLED", True)
    root = tmp_path / "2030-01-11"
    paths = NightPaths(
        "2030-01-11", root, root / "datos", root / "imagenes", root / "productos"
    )
    candidates = paths.meteor_candidates
    videos = candidates / "videos"
    videos.mkdir(parents=True)
    (candidates / "deteccion_meteoros.ok").write_text("status=completed\n", encoding="utf-8")
    with (candidates / "candidatos_meteoros.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(["timestamp"])
    (videos / "deteccion_videos_meteoros.error").write_text("status=error\n", encoding="utf-8")

    summary = read_candidate_summary(paths)

    assert summary["image_state"] == COMPLETED
    assert summary["image_count"] == 0
    assert summary["video_state"] == ERROR
    assert summary["video_count"] is None


def test_candidate_partial_outputs_without_terminal_marker_are_pending(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(config, "METEOR_DETECTION_ENABLED", True)
    monkeypatch.setattr(config, "METEOR_VIDEO_DETECTION_ENABLED", True)
    root = tmp_path / "2030-01-11"
    paths = NightPaths(
        "2030-01-11", root, root / "datos", root / "imagenes", root / "productos"
    )
    candidates = paths.meteor_candidates
    videos = candidates / "videos"
    videos.mkdir(parents=True)
    (candidates / "candidatos_meteoros.csv").write_text(
        "timestamp\n2030-01-11T23:00:00\n", encoding="utf-8"
    )

    summary = read_candidate_summary(paths)

    assert summary["image_state"] == PENDING
    assert summary["image_count"] is None
    assert summary["video_state"] == PENDING
    assert summary["total_count"] is None


def test_candidate_debug_images_are_read_from_detector_csvs_safely(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(config, "METEOR_DETECTION_ENABLED", True)
    monkeypatch.setattr(config, "METEOR_VIDEO_DETECTION_ENABLED", True)
    root = tmp_path / "2030-01-11"
    paths = NightPaths(
        "2030-01-11", root, root / "datos", root / "imagenes", root / "productos"
    )
    candidates = paths.meteor_candidates
    videos = candidates / "videos"
    debug = videos / "debug"
    debug.mkdir(parents=True)
    photo = candidates / "foto_candidato.jpg"
    video = debug / "video_debug.jpg"
    outside = root / "fuera.jpg"
    photo.write_bytes(b"photo")
    video.write_bytes(b"video")
    outside.write_bytes(b"outside")
    (candidates / "deteccion_meteoros.ok").write_text("status=completed\n", encoding="utf-8")
    (videos / "deteccion_videos_meteoros.ok").write_text("status=completed\n", encoding="utf-8")
    with (candidates / "candidatos_meteoros.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["timestamp", "candidate_image"])
        writer.writeheader()
        writer.writerow({"timestamp": "2030-01-11T22:00:00", "candidate_image": photo.name})
        writer.writerow({"timestamp": "2030-01-11T22:02:00", "candidate_image": "../fuera.jpg"})
    with (videos / "candidatos_meteoros_video.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["timestamp", "event_type", "debug_image"])
        writer.writeheader()
        writer.writerow(
            {
                "timestamp": "2030-01-11T23:00:00",
                "event_type": "slow_moving_point",
                "debug_image": "debug/video_debug.jpg",
            }
        )

    summary = read_candidate_summary(paths)

    assert [item["event_type"] for item in summary["candidate_images"]] == [
        "photographic_candidate",
        "slow_moving_point",
    ]
    assert all(item["image_path"].is_file() for item in summary["candidate_images"])


def test_all_candidate_images_are_returned_without_sampling(tmp_path) -> None:
    items = []
    for index in range(20):
        image = tmp_path / f"{index:02d}.jpg"
        image.write_bytes(b"image")
        items.append(
            {
                "timestamp": f"2030-01-11T22:{index:02d}:00",
                "event_type": "transient_trace",
                "image_path": image,
            }
        )

    selected, total = _selected_candidate_images({"candidate_images": items})

    assert total == 20
    assert len(selected) == 20
    assert selected == items
    assert _candidate_type_text("transient_trace") == "Traza rápida detectada"
    assert _candidate_type_text("slow_moving_point") == "Objeto móvil detectado"


def test_cloud_graph_has_only_instantaneous_cloud_cover() -> None:
    pdf = _PdfCapture()
    data = pd.DataFrame(
        {
            "_timestamp": [
                datetime(2030, 1, 16, 22, 0),
                datetime(2030, 1, 16, 22, 2),
            ],
            "cobertura_nubes_area_cielo_pct": [20.0, 85.0],
        }
    )

    _cloud_time_page(pdf, "2030-01-16", data, 1)

    assert pdf.figure is not None
    graph = next(axis for axis in pdf.figure.axes if axis.get_ylabel() == "Cobertura (%)")
    assert len(graph.lines) == 1
    assert [text.get_text() for text in graph.get_legend().get_texts()] == [
        "Cobertura nubosa instantánea"
    ]
    plt.close(pdf.figure)


def test_representative_caption_only_shows_time_and_cloud_cover(
    tmp_path, monkeypatch
) -> None:
    image = tmp_path / "representative.png"
    plt.imsave(image, [[0.0, 1.0], [1.0, 0.0]], cmap="gray")
    monkeypatch.setattr(design, "_summary_content", lambda *_args, **_kwargs: None)
    pdf = _PdfCapture()
    data = pd.DataFrame(
        {"_timestamp": [pd.Timestamp("2030-01-16T22:00:00")]}
    )

    _opening_page(
        pdf,
        "Informe nocturno",
        "2030-01-16",
        data,
        image,
        {
            "timestamp": "2030-01-17T05:26:00",
            "cobertura_imagen_area_cielo_pct": "57.31",
            "cobertura_media_area_cielo_pct": "57.16",
            "criterio": "cobertura nubosa próxima a la media nocturna",
        },
        None,
    )

    assert pdf.figure is not None
    visible = "\n".join(text.get_text() for text in pdf.figure.texts)
    assert "Hora de la imagen: 05:26" in visible
    assert "Cobertura nubosa de la imagen: 57.31 %" in visible
    assert "Intervalo de datos científicos NOCHE:" in visible
    assert "Datos incluidos:" not in visible
    assert "57.16" not in visible
    assert "Criterio:" not in visible
    plt.close(pdf.figure)


def test_first_page_summary_includes_valid_global_brightness() -> None:
    figure = design._page("Informe nocturno", "2030-01-16", 1)
    data = pd.DataFrame(
        {
            "_timestamp": [pd.Timestamp("2030-01-16T22:00:00")],
            "lux": [float("nan")],
        }
    )

    design._summary_content(
        figure,
        "Informe nocturno",
        "2030-01-16",
        data,
        None,
        {
            "brightness_night_global_moon_excluded": "28.03",
            "quality_flag_night_global_moon_excluded": "VALID",
        },
    )

    visible = "\n".join(
        cell.get_text().get_text()
        for axis in figure.axes
        for table in axis.tables
        for cell in table.get_celld().values()
    )
    assert "Brillo global nocturno" in visible
    assert "28.03" in visible
    assert "ud." in visible
    plt.close(figure)


def test_capture_mean_brightness_is_not_part_of_pdf_generator() -> None:
    source = inspect.getsource(design)
    assert "Brillo medio instrumental por captura" not in source
    assert "brillo_medio" not in source


def test_grid_offset_metric_is_not_part_of_pdf_generator() -> None:
    source = inspect.getsource(design)
    assert "Desfase de inicio del ciclo" not in source
    assert "respecto a la rejilla" not in source


def test_surveillance_uses_final_operational_cloudiness_explanation() -> None:
    pdf = _PdfCapture()
    _surveillance_page(pdf, "2030-01-16", {}, 1)

    visible = " ".join(text.get_text() for text in pdf.figure.texts)
    assert (
        "La suspensión de la grabación por nubosidad responde a un criterio "
        "operativo; los errores de vídeo son pérdidas técnicas y los huecos sin "
        "diagnóstico corresponden a pérdidas no explicadas."
    ) in visible
    assert "La nubosidad es una decisión operativa" not in visible
    plt.close(pdf.figure)


def test_detection_summary_uses_direct_terms_without_thumbnails(tmp_path) -> None:
    image = tmp_path / "debug.png"
    plt.imsave(image, [[0.0, 1.0], [1.0, 0.0]], cmap="gray")
    summary = {
        "image_state": "COMPLETED",
        "image_count": 0,
        "video_state": "COMPLETED",
        "video_transient_trace_count": 1,
        "video_slow_moving_point_count": 1,
        "total_count": 2,
        "candidate_images": [
            {
                "timestamp": "2030-01-16T22:01:00",
                "event_type": "transient_trace",
                "image_path": image,
            },
            {
                "timestamp": "2030-01-16T22:02:00",
                "event_type": "slow_moving_point",
                "image_path": image,
            },
        ],
    }
    pdf = _PdfCapture()

    _candidate_page(pdf, "2030-01-16", summary, 1)

    assert pdf.figure is not None
    visible = "\n".join(
        [text.get_text() for text in pdf.figure.texts]
        + [
            cell.get_text().get_text()
            for axis in pdf.figure.axes
            for table in axis.tables
            for cell in table.get_celld().values()
        ]
    )
    assert "Trazas rápidas detectadas" in visible
    assert "Objetos móviles detectados" in visible
    assert "Detecciones fotográficas" in visible
    assert "transient_trace" not in visible
    assert "slow_moving_point" not in visible
    assert "marcador" not in visible.lower()
    assert "Revisión visual" not in visible
    assert "Montajes de diagnóstico" not in visible
    assert len([axis for axis in pdf.figure.axes if axis.images]) == 0
    plt.close(pdf.figure)


def test_detection_gallery_shows_every_image_without_sampling(tmp_path) -> None:
    event_types = (
        ["photographic_candidate"]
        + ["transient_trace", "transient_trace"]
        + ["slow_moving_point"] * 5
    )
    items = []
    for index, event_type in enumerate(event_types):
        image = tmp_path / f"debug_{index}.png"
        plt.imsave(image, [[0.0, 0.5, 1.0], [1.0, 0.5, 0.0]], cmap="gray")
        items.append(
            {
                "timestamp": f"2030-01-16T22:{index:02d}:00",
                "event_type": event_type,
                "image_path": image,
            }
        )
    pdf = _PdfCapture()

    next_page = _candidate_gallery_pages(
        pdf, "2030-01-16", {"candidate_images": items}, 10
    )

    image_axes = [axis for figure in pdf.figures for axis in figure.axes if axis.images]
    visible = "\n".join(
        text.get_text() for figure in pdf.figures for text in figure.texts
    )
    assert len(image_axes) == len(items)
    assert all(1 <= len([axis for axis in figure.axes if axis.images]) <= 3 for figure in pdf.figures)
    assert next_page == 14  # 1 página foto + 1 trazas + 2 objetos móviles.
    assert "Objetos móviles detectados (1/2)" in visible
    assert "Objetos móviles detectados (2/2)" in visible
    assert "Revisión visual" not in visible
    assert "Montajes de diagnóstico" not in visible
    assert "transient_trace" not in visible
    assert "slow_moving_point" not in visible
    for figure in pdf.figures:
        plt.close(figure)


@pytest.mark.parametrize("count, expected_pages", [(0, 0), (1, 1), (2, 1), (3, 1), (4, 2), (7, 3)])
def test_detection_gallery_paginates_up_to_three_without_omissions(
    tmp_path, count, expected_pages
) -> None:
    items = []
    for index in range(count):
        image = tmp_path / f"object_{index}.jpg"
        Image.new("RGB", (640, 320), (30 + index, 50, 70)).save(image)
        items.append(
            {
                "timestamp": f"2030-01-16T22:{index:02d}:00",
                "event_type": "slow_moving_point",
                "image_path": image,
            }
        )
    pdf = _PdfCapture()

    next_page = _candidate_gallery_pages(
        pdf, "2030-01-16", {"candidate_images": items}, 10
    )

    rendered = [axis for figure in pdf.figures for axis in figure.axes if axis.images]
    assert len(pdf.figures) == expected_pages
    assert next_page == 10 + expected_pages
    assert len(rendered) == count
    assert all(len([axis for axis in figure.axes if axis.images]) <= 3 for figure in pdf.figures)
    for figure in pdf.figures:
        plt.close(figure)


def test_candidate_image_is_reduced_only_in_memory(tmp_path) -> None:
    original = tmp_path / "large_debug.jpg"
    Image.new("RGB", (1920, 960), (90, 110, 130)).save(original, quality=95)
    original_size = Image.open(original).size

    embedded = _candidate_image_for_report(
        {
            "event_type": "slow_moving_point",
            "image_path": original,
        }
    )

    assert embedded.width <= 1200
    assert embedded.height <= 600
    assert embedded.width < original_size[0]
    assert Image.open(original).size == original_size


def test_spatial_cloudiness_name_is_consistent_in_page_and_traceability(tmp_path) -> None:
    page_pdf = _PdfCapture()
    _nightly_cloud_frequency_page(
        page_pdf,
        "2030-01-16",
        {"quality_flag_night_global": "INVALID"},
        None,
        1,
    )
    trace_pdf = _PdfCapture()
    _traceability_page(
        trace_pdf,
        "2030-01-16",
        [],
        [],
        2,
        cloud_summary={"quality_flag_night_global": "INVALID"},
        cloud_map=tmp_path / "missing.png",
    )

    page_text = "\n".join(text.get_text() for text in page_pdf.figure.texts)
    trace_text = " ".join(
        "\n".join(text.get_text() for text in trace_pdf.figure.texts).split()
    )
    assert "Frecuencia espacial de nubosidad nocturna" in page_text
    assert "Frecuencia espacial de nubosidad nocturna" in trace_text
    assert "Frecuencia de nubosidad nocturna" not in page_text
    for figure in (page_pdf.figure, trace_pdf.figure):
        plt.close(figure)


def test_valid_science_is_not_invalidated_when_graphic_map_is_missing(tmp_path) -> None:
    trace_pdf = _PdfCapture()
    _traceability_page(
        trace_pdf,
        "2030-01-13",
        [],
        [],
        1,
        brightness_summary={"quality_flag_night_global_moon_excluded": "VALID"},
        brightness_map=tmp_path / "missing_brightness.png",
        cloud_summary={"quality_flag_night_global": "VALID"},
        cloud_map=tmp_path / "missing_cloud.png",
    )
    brightness_pdf = _PdfCapture()
    _nightly_brightness_page(
        brightness_pdf,
        "2030-01-13",
        {"quality_flag_night_global_moon_excluded": "VALID"},
        None,
        1,
    )
    cloud_pdf = _PdfCapture()
    _nightly_cloud_frequency_page(
        cloud_pdf,
        "2030-01-13",
        {"quality_flag_night_global": "VALID"},
        None,
        1,
    )

    trace_text = " ".join(
        "\n".join(text.get_text() for text in trace_pdf.figure.texts).split()
    )
    assert trace_text.count("Estado científico VÁLIDO · mapa gráfico no disponible") == 2
    for figure in (brightness_pdf.figure, cloud_pdf.figure):
        visible = "\n".join(
            text.get_text() for axis in figure.axes for text in axis.texts
        )
        assert "Estado científico: VÁLIDO" in visible
        assert "Mapa gráfico no disponible" in visible
        assert "Producto científico INVÁLIDO" not in visible
    for figure in (trace_pdf.figure, brightness_pdf.figure, cloud_pdf.figure):
        plt.close(figure)


def test_candidate_page_without_candidates_remains_clean() -> None:
    pdf = _PdfCapture()
    _candidate_page(
        pdf,
        "2030-01-16",
        {
            "image_state": "COMPLETED",
            "image_count": 0,
            "video_state": "COMPLETED",
            "video_transient_trace_count": 0,
            "video_slow_moving_point_count": 0,
            "total_count": 0,
            "candidate_images": [],
        },
        1,
    )
    assert pdf.figure is not None
    assert any(
        "No hay productos visuales de detecciones" in text.get_text()
        for text in pdf.figure.texts
    )
    plt.close(pdf.figure)


def test_invalid_scientific_products_do_not_load_existing_maps(tmp_path, monkeypatch) -> None:
    map_path = tmp_path / "map.png"
    map_path.write_bytes(b"not-an-image")
    calls = []
    monkeypatch.setattr(design.mpimg, "imread", lambda path: calls.append(path))

    brightness_pdf = _PdfCapture()
    _nightly_brightness_page(
        brightness_pdf,
        "2030-01-11",
        {"quality_flag_night_global_moon_excluded": "INVALID"},
        map_path,
        1,
    )
    cloud_pdf = _PdfCapture()
    _nightly_cloud_frequency_page(
        cloud_pdf,
        "2030-01-11",
        {"quality_flag_night_global": "INVALID"},
        map_path,
        1,
    )

    assert calls == []
    for figure in (brightness_pdf.figure, cloud_pdf.figure):
        assert figure is not None
        assert any(
            "El mapa se omite" in text.get_text()
            for axis in figure.axes
            for text in axis.texts
        )
        plt.close(figure)
