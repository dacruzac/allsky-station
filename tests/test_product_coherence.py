from __future__ import annotations

import csv

from estacion_allsky.brightness_products import _atomic_upsert_csv
from estacion_allsky.product_coherence import validate_manifest, write_manifest


def test_manifest_binds_hourly_summary_map_and_night(tmp_path) -> None:
    hourly = tmp_path / "brillo_horario_2030-01-16.csv"
    hourly.write_text("night_id,value\n2030-01-16,42\n", encoding="utf-8")
    map_path = tmp_path / "brillo_nocturno_2030-01-16.png"
    map_path.write_bytes(b"map-v1")
    manifest = tmp_path / "brillo_nocturno_2030-01-16.product.json"
    summary = {"night_id": "2030-01-16", "quality": "VALID", "value": "42"}

    write_manifest(
        manifest,
        product="brightness_moon_excluded",
        night_id="2030-01-16",
        hourly_csv=hourly,
        summary=summary,
        map_path=map_path,
    )

    valid, _reason = validate_manifest(
        manifest,
        product="brightness_moon_excluded",
        night_id="2030-01-16",
        hourly_csv=hourly,
        summary=summary,
        map_path=map_path,
    )
    assert valid

    hourly.write_text("night_id,value\n2030-01-16,43\n", encoding="utf-8")
    valid, reason = validate_manifest(
        manifest,
        product="brightness_moon_excluded",
        night_id="2030-01-16",
        hourly_csv=hourly,
        summary=summary,
        map_path=map_path,
    )
    assert not valid
    assert reason == "productos de ejecuciones distintas"


def test_manifest_rejects_summary_from_another_night(tmp_path) -> None:
    hourly = tmp_path / "hourly.csv"
    hourly.write_text("x\n1\n", encoding="utf-8")
    map_path = tmp_path / "map.png"
    map_path.write_bytes(b"map")
    manifest = tmp_path / "manifest.json"
    summary = {"night_id": "2030-01-16", "quality": "VALID"}
    write_manifest(
        manifest,
        product="cloud_frequency",
        night_id="2030-01-16",
        hourly_csv=hourly,
        summary=summary,
        map_path=map_path,
    )

    valid, reason = validate_manifest(
        manifest,
        product="cloud_frequency",
        night_id="2030-01-17",
        hourly_csv=hourly,
        summary=summary,
        map_path=map_path,
    )
    assert not valid
    assert "otra noche" in reason


def test_atomic_upsert_discards_legacy_rows_without_current_key(tmp_path) -> None:
    path = tmp_path / "summary.csv"
    path.write_text("legacy_id,value\n2030-01-15,12\n", encoding="utf-8")

    _atomic_upsert_csv(
        path,
        ["night_id", "value"],
        "night_id",
        {"night_id": "2030-01-16", "value": 42},
    )

    with path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert rows == [{"night_id": "2030-01-16", "value": "42"}]
