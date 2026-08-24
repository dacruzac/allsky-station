import csv
from datetime import datetime
import logging

from app import config
from estacion_allsky import meteor_video


def test_nonempty_h264_is_recovered_after_capture_timeout(tmp_path, monkeypatch):
    observations = tmp_path / "observaciones"
    night_root = observations / "2030-01" / "2030-01-06"
    monkeypatch.setattr(config, "OBSERVATIONS_ROOT", observations)
    monkeypatch.setattr(config, "STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr(config, "METEOR_VIDEO_ENABLED", False)
    monkeypatch.setattr(config, "METEOR_VIDEO_CODEC", "h264")
    monkeypatch.setattr(config, "METEOR_VIDEO_STOP_MARGIN_SEC", 3)
    monkeypatch.setattr(config, "METEOR_VIDEO_FINALIZE_RESERVE_SEC", 6)
    monkeypatch.setattr(
        meteor_video, "_now", lambda: datetime(2030, 1, 6, 20, 1, 51)
    )
    monkeypatch.setattr(
        meteor_video,
        "_system_metrics",
        lambda *_args: {
            "cpu_temperature_c": 48.0,
            "cpu_load_1m": 0.5,
            "memory_used_pct": 30.0,
        },
    )
    monkeypatch.setattr(
        meteor_video,
        "_inspect_video",
        lambda *_args: {"measured_fps": 2.0, "width": 1280, "height": 960},
    )

    def fail_after_writing(output_path, **_kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"nonempty-h264")
        raise TimeoutError("rpicam-vid tardo en cerrar")

    def recover(source_path, output_path, **_kwargs):
        output_path.write_bytes(source_path.read_bytes())
        return 0.5

    monkeypatch.setattr(meteor_video, "record_meteor_video", fail_after_writing)
    monkeypatch.setattr(meteor_video, "remux_h264_to_mp4", recover)

    controller = meteor_video.AutomaticMeteorVideoController(logging.getLogger("test"))
    controller._record_segment(
        night_root,
        datetime(2030, 1, 6, 20, 0, 10),
        datetime(2030, 1, 6, 20, 2, 0),
        101.0,
        -20.0,
        10.0,
        "current_scientific_image",
        48.0,
    )

    diagnostic = night_root / "datos" / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME
    with diagnostic.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["status"] == "completed_recovered"
    assert "rpicam-vid tardo en cerrar" in row["error"]
    assert row["video_path"].endswith(".mp4")
    assert not (night_root / "videos" / "video_20300106_200010.h264").exists()
