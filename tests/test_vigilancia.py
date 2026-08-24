import csv
from datetime import datetime

import pandas as pd
import pytest

from app import config
from app.modules.noches import NightPaths
from app.modules.vigilancia import calculate_night_surveillance
from app.modules.vigilancia import _astronomical_night_windows
from app.modules.vigilancia import _scientific_delay_metrics


def test_surveillance_separates_photo_video_and_uncovered_time(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(config, "MODE_DEFINITION_METHOD", "time")
    root = tmp_path / "2030-01-05"
    paths = NightPaths(
        "2030-01-05", root, root / "datos", root / "imagenes", root / "productos"
    )
    paths.data.mkdir(parents=True)
    data = pd.DataFrame(
        {
            "_timestamp": [
                datetime(2030, 1, 5, 19, 58),
                datetime(2030, 1, 5, 20, 0),
                datetime(2030, 1, 5, 20, 2),
                datetime(2030, 1, 5, 20, 4),
            ],
            "mode": ["CREPUSCULO", "NOCHE", "NOCHE", "CREPUSCULO"],
            "shutter_s": [1, 6, 6, 1],
        }
    )
    diagnostic = paths.data / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME
    with diagnostic.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "segment_start",
                "segment_end",
                "video_path",
                "status",
                "error",
                "next_scientific_capture_time",
            ],
        )
        writer.writeheader()
        writer.writerows(
            [
                {
                    "segment_start": "2030-01-05T20:00:10+01:00",
                    "segment_end": "2030-01-05T20:01:50+01:00",
                    "video_path": "videos/video_1.mp4",
                    "status": "completed_recovered",
                    "error": "captura recuperada tras timeout",
                    "next_scientific_capture_time": "2030-01-05T20:02:00+01:00",
                },
                {
                    "segment_start": "2030-01-05T20:02:10+01:00",
                    "segment_end": "2030-01-05T20:03:50+01:00",
                    "video_path": "videos/video_2.mp4",
                    "status": "completed",
                    "error": "",
                    "next_scientific_capture_time": "2030-01-05T20:04:00+01:00",
                },
            ]
        )

    metrics = calculate_night_surveillance(data, paths)

    assert metrics["vigilancia_noche_duracion_s"] == 240.0
    assert metrics["vigilancia_fotos_s"] == 12.0
    assert metrics["vigilancia_video_s"] == 150.0
    assert metrics["vigilancia_total_s"] == 162.0
    assert metrics["vigilancia_sin_captura_s"] == 78.0
    assert metrics["vigilancia_fotos_pct"] == pytest.approx(5.0)
    assert metrics["vigilancia_video_pct"] == pytest.approx(62.5, abs=0.001)
    assert metrics["vigilancia_sin_captura_pct"] == pytest.approx(32.5, abs=0.001)
    assert metrics["vigilancia_perdida_cambios_margen_s"] == 18.0
    assert metrics["vigilancia_perdida_otros_s"] == 60.0
    assert (
        metrics["vigilancia_perdida_cambios_margen_s"]
        + metrics["vigilancia_perdida_otros_s"]
        == metrics["vigilancia_sin_captura_s"]
    )


def test_surveillance_attributes_cloud_policy_without_early_resume(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(config, "MODE_DEFINITION_METHOD", "time")
    root = tmp_path / "2030-01-05"
    paths = NightPaths(
        "2030-01-05", root, root / "datos", root / "imagenes", root / "productos"
    )
    paths.data.mkdir(parents=True)
    data = pd.DataFrame(
        {
            "_timestamp": [
                datetime(2030, 1, 5, 19, 58),
                datetime(2030, 1, 5, 20, 0),
                datetime(2030, 1, 5, 20, 2),
                datetime(2030, 1, 5, 20, 4),
            ],
            "mode": ["CREPUSCULO", "NOCHE", "NOCHE", "CREPUSCULO"],
            "shutter_s": [1, 6, 6, 1],
        }
    )
    diagnostic = paths.data / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME
    with diagnostic.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "segment_start",
                "segment_end",
                "video_path",
                "status",
                "error",
                "next_scientific_capture_time",
            ],
        )
        writer.writeheader()
        writer.writerows(
            [
                {
                    "segment_start": "2030-01-05T20:00:10+01:00",
                    "segment_end": "2030-01-05T20:00:10+01:00",
                    "video_path": "",
                    "status": "skipped",
                    "error": "cloud_coverage_above_threshold",
                    "next_scientific_capture_time": "2030-01-05T20:02:00+01:00",
                },
                {
                    "segment_start": "2030-01-05T20:02:10+01:00",
                    "segment_end": "2030-01-05T20:03:50+01:00",
                    "video_path": "videos/video_2.mp4",
                    "status": "completed",
                    "error": "",
                    "next_scientific_capture_time": "2030-01-05T20:04:00+01:00",
                },
            ]
        )

    metrics = calculate_night_surveillance(data, paths)

    assert metrics["vigilancia_perdida_nubosidad_umbral_s"] == 114.0
    assert metrics["vigilancia_perdida_nubosidad_espera_s"] == 0.0
    assert metrics["vigilancia_perdida_nubosidad_s"] == (
        metrics["vigilancia_perdida_nubosidad_umbral_s"]
        + metrics["vigilancia_perdida_nubosidad_espera_s"]
    )
    assert metrics["vigilancia_perdida_cambios_margen_s"] == 4.0
    assert metrics["vigilancia_perdida_otros_s"] == 60.0
    assert metrics["vigilancia_sin_captura_s"] == 178.0


def test_astronomical_denominator_includes_time_without_csv_rows(monkeypatch) -> None:
    from estacion_allsky import astronomy

    monkeypatch.setattr(config, "MODE_DEFINITION_METHOD", "solar_altitude")
    monkeypatch.setattr(
        astronomy,
        "get_solar_altitude",
        lambda moment: -20.0 if moment.hour >= 22 or moment.hour < 4 else -10.0,
    )

    intervals = _astronomical_night_windows("2030-01-05")

    assert len(intervals) == 1
    assert (intervals[0][1] - intervals[0][0]).total_seconds() == pytest.approx(
        6 * 3600, abs=1
    )


def test_completion_uses_clock_aligned_slots_without_off_by_one(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "MODE_DEFINITION_METHOD", "time")
    monkeypatch.setattr(config, "ACQUISITION_INTERVAL_MINUTES", 2)
    root = tmp_path / "2030-01-05"
    paths = NightPaths(
        "2030-01-05", root, root / "datos", root / "imagenes", root / "productos"
    )
    paths.data.mkdir(parents=True)
    data = pd.DataFrame(
        {
            "_timestamp": [
                datetime(2030, 1, 5, 19, 58),
                datetime(2030, 1, 5, 20, 0),
                datetime(2030, 1, 5, 20, 2),
                datetime(2030, 1, 5, 20, 4),
            ],
            "mode": ["CREPUSCULO", "NOCHE", "NOCHE", "CREPUSCULO"],
            "imagen": ["a.jpg", "b.jpg", "c.jpg", "d.jpg"],
            "shutter_s": [1, 6, 6, 1],
        }
    )

    metrics = calculate_night_surveillance(data, paths)

    assert metrics["vigilancia_capturas_previstas"] == 2
    assert metrics["vigilancia_capturas_realizadas"] == 2
    assert metrics["vigilancia_completitud_adquisicion_pct"] == 100.0


def test_scientific_delay_ignores_empty_values_instead_of_turning_them_into_zero() -> None:
    metrics = _scientific_delay_metrics(
        [
            {"scientific_capture_delay_s": ""},
            {"scientific_capture_delay_s": "0.250"},
            {"scientific_capture_delay_s": "1.000"},
            {"scientific_capture_delay_s": "invalid"},
        ]
    )

    assert metrics["vigilancia_retraso_captura_muestras"] == 2
    assert metrics["vigilancia_retraso_captura_medio_s"] == 0.625
    assert metrics["vigilancia_retraso_captura_max_s"] == 1.0
