from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from estacion_allsky import meteor_video_detection as detector


def _empty_frame() -> np.ndarray:
    return np.zeros((240, 320), dtype=np.uint8)


def test_transient_trace_must_be_brighter_than_both_neighbours() -> None:
    previous = _empty_frame()
    current = _empty_frame()
    following = _empty_frame()
    cv2.line(current, (140, 110), (180, 125), 80, 2)

    candidate = detector._best_trace(previous, current, following)

    assert candidate is not None
    assert candidate[-2] >= 0.9
    assert candidate[-1] >= 5.0


def test_persistent_cloud_edge_is_not_a_transient_trace() -> None:
    previous = _empty_frame()
    current = _empty_frame()
    following = _empty_frame()
    cv2.line(current, (140, 110), (180, 125), 80, 2)
    cv2.line(following, (140, 110), (180, 125), 80, 2)

    assert detector._best_trace(previous, current, following) is None


def test_slow_track_quality_recognises_monotonic_compact_motion() -> None:
    residuals = np.zeros((20, 240, 320), dtype=np.int16)
    for frame_index in range(20):
        residuals[frame_index, 120, 140 + 2 * frame_index] = 30
    peak = np.max(residuals, axis=0).astype(np.uint8)
    binary_peak = np.where(peak >= 12, 255, 0).astype(np.uint8)
    line = (140, 120, 178, 120)

    strength, monotonic, density = detector._slow_track_temporal_quality(
        residuals,
        binary_peak,
        detector._video_mask(240, 320),
        line,
        12,
        38.0,
    )

    assert strength >= 2.0
    assert monotonic >= 0.95
    assert density <= 1.2


def test_candidate_geometry_uses_neutral_video_mask() -> None:
    geometry = detector._candidate_clip_geometry(1280, 960)

    assert (geometry.center_x, geometry.center_y, geometry.radius) == (640, 480, 480)
    assert geometry.side == 960
    assert (geometry.crop_x, geometry.crop_y) == (160, 0)
    assert (geometry.pad_left, geometry.pad_top) == (0, 0)
    assert (geometry.padded_width, geometry.padded_height) == (1280, 960)


def test_candidate_window_adds_margins_and_stays_inside_source() -> None:
    transient = SimpleNamespace(
        event_type="transient_trace", frame_time_s=4.0, event_end_s=4.0
    )
    slow = SimpleNamespace(
        event_type="slow_moving_point", frame_time_s=5.0, event_end_s=20.0
    )
    near_end = SimpleNamespace(
        event_type="transient_trace", frame_time_s=98.0, event_end_s=98.0
    )

    assert detector._candidate_clip_window(transient, 100.0, 3.0, 3.0) == (1.0, 7.0)
    assert detector._candidate_clip_window(slow, 100.0, 3.0, 3.0) == (2.0, 23.0)
    assert detector._candidate_clip_window(near_end, 100.0, 3.0, 3.0) == (95.0, 100.0)


def test_fast_candidate_gets_seven_extra_seconds_per_side(monkeypatch) -> None:
    monkeypatch.setattr(detector.config, "METEOR_VIDEO_CANDIDATE_PRE_MARGIN_SEC", 3.0)
    monkeypatch.setattr(detector.config, "METEOR_VIDEO_CANDIDATE_POST_MARGIN_SEC", 3.0)
    monkeypatch.setattr(
        detector.config, "METEOR_VIDEO_CANDIDATE_FAST_EXTRA_PRE_MARGIN_SEC", 7.0
    )
    monkeypatch.setattr(
        detector.config, "METEOR_VIDEO_CANDIDATE_FAST_EXTRA_POST_MARGIN_SEC", 7.0
    )
    fast = SimpleNamespace(
        event_type="transient_trace", frame_time_s=20.0, event_end_s=20.0
    )
    slow = SimpleNamespace(
        event_type="slow_moving_point", frame_time_s=20.0, event_end_s=25.0
    )

    assert detector._candidate_clip_window(fast, 100.0) == (10.0, 30.0)
    assert detector._candidate_clip_window(slow, 100.0) == (17.0, 28.0)


def test_ffmpeg_rotation_matches_scientific_opencv_sign(monkeypatch) -> None:
    # La orientación pertenece al perfil de cada cámara; el valor sintético
    # comprueba únicamente la conversión de signo.
    monkeypatch.setattr(detector.config, "IMAGE_ROTATION_DEGREES", -90.0)
    geometry = detector._candidate_clip_geometry(1280, 960)
    video_filter = detector._candidate_video_filter(geometry)

    assert "pad=1280:960:0:0:color=black" in video_filter
    assert "crop=960:960:160:0" in video_filter
    # IMAGE_ROTATION_DEGREES=-90 in OpenCV is +90 in FFmpeg coordinates.
    assert "rotate=90.00000000*PI/180" in video_filter


def test_slow_video_candidate_gets_tracked_speed() -> None:
    candidate = detector.VideoCandidate(
        source_video="video_20300101_220000.mp4",
        candidate_video="video_20300101_220000.mp4",
        timestamp="2030-01-01T22:00:00",
        event_type="slow_moving_point",
        frame_index=10,
        frame_time_s=5.0,
        event_end_s=15.0,
        detection_x1=640,
        detection_y1=480,
        detection_x2=640,
        detection_y2=720,
        debug_image="",
        score=1.0,
        line_length_px=1.0,
        line_width_px=1.0,
        mean_temporal_excess=1.0,
        threshold=1,
        support=1.0,
        local_area_px=1.0,
        two_sided_support=0.0,
        two_sided_mean_ratio=0.0,
        track_strength_ratio=1.0,
        track_monotonic_fraction=1.0,
        track_corridor_density=1.0,
    )

    detector._populate_trajectory_metrics(candidate, 1280, 960, 2.0, 1)

    assert candidate.trajectory_direction_known is True
    assert candidate.trajectory_angular_length_deg == pytest.approx(45.0, abs=0.1)
    assert candidate.event_duration_s == pytest.approx(10.0)
    assert candidate.apparent_angular_speed_deg_s == pytest.approx(4.5, abs=0.02)
    assert candidate.apparent_angular_speed_is_lower_bound is False


def test_transient_speed_uses_recorded_exposure_as_lower_bound() -> None:
    candidate = detector.VideoCandidate(
        source_video="video_20300101_220000.mp4",
        candidate_video="video_20300101_220000.mp4",
        timestamp="2030-01-01T22:00:00",
        event_type="transient_trace",
        frame_index=10,
        frame_time_s=5.0,
        event_end_s=5.0,
        detection_x1=640,
        detection_y1=480,
        detection_x2=640,
        detection_y2=720,
        debug_image="",
        score=1.0,
        line_length_px=1.0,
        line_width_px=1.0,
        mean_temporal_excess=1.0,
        threshold=1,
        support=1.0,
        local_area_px=1.0,
        two_sided_support=1.0,
        two_sided_mean_ratio=1.0,
        track_strength_ratio=0.0,
        track_monotonic_fraction=0.0,
        track_corridor_density=0.0,
    )

    detector._populate_trajectory_metrics(
        candidate, 1280, 960, 2.0, 1, exposure_us=250_000, gain=20
    )

    assert candidate.source_exposure_us == 250_000
    assert candidate.source_gain == pytest.approx(20.0)
    assert candidate.event_duration_s == pytest.approx(0.25)
    assert candidate.apparent_angular_speed_deg_s == pytest.approx(180.0, abs=0.1)
    assert candidate.apparent_angular_speed_is_lower_bound is True
    assert candidate.apparent_angular_speed_method == (
        "angular_length_over_recorded_video_exposure"
    )
