import csv
from datetime import datetime
import logging
from pathlib import Path

from app import config
from estacion_allsky import solar_eclipse_video


def _configure(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OBSERVATIONS_ROOT", tmp_path / "observaciones")
    monkeypatch.setattr(config, "SOLAR_ECLIPSE_VIDEO_ENABLED", True)
    monkeypatch.setattr(
        config, "SOLAR_ECLIPSE_VIDEO_START", "2030-01-01T18:00:00+00:00"
    )
    monkeypatch.setattr(
        config, "SOLAR_ECLIPSE_VIDEO_END", "2030-01-01T20:00:00+00:00"
    )
    monkeypatch.setattr(config, "METEOR_VIDEO_STOP_MARGIN_SEC", 3)
    monkeypatch.setattr(config, "METEOR_VIDEO_FINALIZE_RESERVE_SEC", 6)
    monkeypatch.setattr(config, "SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB", 0)


def test_event_is_inert_outside_its_one_off_window(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr(
        solar_eclipse_video,
        "_now",
        lambda: datetime.fromisoformat("2030-01-02T19:00:05+00:00"),
    )
    controller = solar_eclipse_video.SolarEclipseVideoController(
        logging.getLogger("test")
    )

    assert controller.after_scientific_capture() is False
    assert not controller.event_root.exists()


def test_invalid_event_config_fails_closed_without_stopping_station(
    tmp_path, monkeypatch
):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "SOLAR_ECLIPSE_VIDEO_START", "fecha-invalida")
    controller = solar_eclipse_video.SolarEclipseVideoController(
        logging.getLogger("test")
    )

    assert controller.after_scientific_capture() is False
    assert controller.event_start is None


def test_event_records_only_until_safe_margin_before_next_photo(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    times = iter(
        [
            datetime.fromisoformat("2030-01-01T19:00:05+00:00"),
            datetime.fromisoformat("2030-01-01T19:01:51+00:00"),
        ]
    )
    monkeypatch.setattr(solar_eclipse_video, "_now", lambda: next(times))
    recorded = {}

    def fake_record(path, duration_s):
        recorded["duration_s"] = duration_s
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"h264")
        return duration_s

    def fake_remux(source, output, **_kwargs):
        output.write_bytes(source.read_bytes())
        return 0.2

    monkeypatch.setattr(
        solar_eclipse_video, "record_solar_eclipse_segment", fake_record
    )
    monkeypatch.setattr(solar_eclipse_video, "remux_h264_to_mp4", fake_remux)
    controller = solar_eclipse_video.SolarEclipseVideoController(
        logging.getLogger("test")
    )

    assert controller.after_scientific_capture() is True
    assert recorded["duration_s"] == 106.0

    diagnostic = controller.event_root / config.SOLAR_ECLIPSE_VIDEO_DIAGNOSTIC_FILENAME
    with diagnostic.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["status"] == "completed"
    assert row["next_scientific_capture_time"] == "2030-01-01T19:02:00+00:00"
    assert row["latest_safe_video_stop_time"] == "2030-01-01T19:01:51+00:00"
    assert row["exposure"] == "auto"


def test_low_disk_space_skips_only_event_video(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB", 3)
    monkeypatch.setattr(
        solar_eclipse_video,
        "_now",
        lambda: datetime.fromisoformat("2030-01-01T19:00:05+00:00"),
    )
    monkeypatch.setattr(
        solar_eclipse_video.shutil,
        "disk_usage",
        lambda _path: solar_eclipse_video.shutil._ntuple_diskusage(10, 9, 1),
    )
    controller = solar_eclipse_video.SolarEclipseVideoController(
        logging.getLogger("test")
    )

    assert controller.after_scientific_capture() is True
    diagnostic = controller.event_root / config.SOLAR_ECLIPSE_VIDEO_DIAGNOSTIC_FILENAME
    with diagnostic.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["status"] == "skipped"
    assert row["error"] == "insufficient_free_storage"
    assert not (controller.event_root / "segmentos").exists()


def test_command_keeps_full_sensor_and_bounded_bitrate(monkeypatch):
    monkeypatch.setattr(config, "SOLAR_ECLIPSE_VIDEO_SENSOR_MODE", "1234:987:10")
    command = solar_eclipse_video.build_solar_eclipse_video_command(
        Path("eclipse.h264"), 60.0
    )

    assert command[command.index("--timeout") + 1] == "60000"
    assert command[command.index("--mode") + 1] == "1234:987:10"
    assert command[command.index("--bitrate") + 1] == "2000000"
    assert "--shutter" not in command
    assert "--gain" not in command
