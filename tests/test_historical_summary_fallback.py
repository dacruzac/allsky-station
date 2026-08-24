from __future__ import annotations

import numpy as np

from estacion_allsky import brightness_products as brightness
from estacion_allsky import cloud_frequency_products as cloud


def test_brightness_summary_is_rebuilt_in_memory_when_monthly_row_is_missing(
    tmp_path, monkeypatch
) -> None:
    night_id = "2030-01-18"
    row = {"night_id": night_id, "window_start": "2030-01-18T22:00:00+01:00"}
    for short_name, long_name in brightness.REGIONS:
        row[f"brightness_{long_name}_moon_excluded"] = "40.0"
        row[f"quality_flag_{long_name}_moon_excluded"] = brightness.QUALITY_VALID
    monkeypatch.setattr(brightness, "monthly_nightly_csv_path", lambda _night: tmp_path / "missing.csv")
    monkeypatch.setattr(brightness, "_read_hourly_rows", lambda _night: [row])
    monkeypatch.setattr(
        brightness,
        "calculate_region_solid_angles",
        lambda _settings: {short_name: 1.0 for short_name, _long_name in brightness.REGIONS},
    )

    summary = brightness.read_nightly_summary(night_id)

    assert summary is not None
    assert summary["quality_flag_night_global_moon_excluded"] == brightness.QUALITY_VALID
    assert summary["brightness_night_global_moon_excluded"] == 40.0
    assert not (tmp_path / "missing.csv").exists()


def test_cloud_summary_is_rebuilt_in_memory_when_monthly_row_is_missing(
    tmp_path, monkeypatch
) -> None:
    night_id = "2030-01-18"
    row = {
        "night_id": night_id,
        "window_start": "2030-01-18T22:00:00+01:00",
        "number_of_images_used": "30",
        "cloudiness_global_percent": "60.0",
        "quality_flag_global": cloud.QUALITY_VALID,
    }
    regions = {}
    for short_name, long_name in cloud.REGIONS:
        row[f"cloudiness_{long_name}_percent"] = "60.0"
        row[f"quality_flag_{long_name}"] = cloud.QUALITY_VALID
        regions[short_name] = np.ones((1, 1), dtype=bool)
    monkeypatch.setattr(cloud, "monthly_nightly_csv_path", lambda _night: tmp_path / "missing.csv")
    monkeypatch.setattr(cloud, "_read_hourly", lambda _night: [row])
    monkeypatch.setattr(
        cloud,
        "_geometry",
        lambda: (
            np.ones((1, 1), dtype=bool),
            np.ones((1, 1), dtype=float),
            np.ones((1, 1), dtype=np.uint8),
            regions,
        ),
    )
    monkeypatch.setattr(
        cloud,
        "_load_nightly_counts",
        lambda _night, shape: (np.zeros(shape, dtype=np.uint32), 0),
    )

    summary = cloud.read_nightly_cloud_frequency_summary(night_id)

    assert summary is not None
    assert summary["quality_flag_night_global"] == cloud.QUALITY_VALID
    assert summary["cloudiness_night_global_percent"] == 60.0
    assert not (tmp_path / "missing.csv").exists()
