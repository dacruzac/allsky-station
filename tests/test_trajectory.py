import math

import pytest

from estacion_allsky.trajectory import (
    angular_trajectory_metrics,
    apparent_speed_metrics,
    calibrated_angular_trajectory_metrics,
)


def test_equidistant_geometry_maps_horizon_quadrants_to_ninety_degrees() -> None:
    metrics = angular_trajectory_metrics(
        100,
        0,
        200,
        100,
        center_x=100,
        center_y=100,
        horizon_radius_px=100,
        image_rotation_degrees=-90,
    )

    assert metrics["trajectory_angular_length_deg"] == pytest.approx(90.0)
    assert metrics["trajectory_start_elevation_deg"] == pytest.approx(0.0)
    assert metrics["trajectory_end_elevation_deg"] == pytest.approx(0.0)
    assert metrics["trajectory_start_sensor_bearing_deg"] == pytest.approx(0.0)
    assert metrics["trajectory_end_sensor_bearing_deg"] == pytest.approx(90.0)
    assert metrics["trajectory_position_angle_aligned_deg"] == pytest.approx(225.0)


def test_speed_marks_single_frame_result_as_lower_bound() -> None:
    result = apparent_speed_metrics(
        8.0,
        event_duration_s=0.5,
        timing_resolution_s=0.5,
        lower_bound=True,
    )

    assert result["apparent_angular_speed_deg_s"] == pytest.approx(16.0)
    assert result["apparent_angular_speed_is_lower_bound"] is True
    assert result["apparent_angular_speed_method"] == (
        "angular_length_over_maximum_single_frame_exposure"
    )


class _EquidistantScientificGeometry:
    CX = 100.0
    CY = 100.0
    FISHEYE_RADIUS_PX = 100.0

    @staticmethod
    def pixel_to_horizontal(x: float, y: float) -> tuple[float, float]:
        dx = x - 100.0
        dy = y - 100.0
        radius = math.hypot(dx, dy)
        elevation = 90.0 - 90.0 * radius / 100.0
        azimuth = math.degrees(math.atan2(dx, -dy)) % 360.0
        return azimuth, elevation


def test_scientific_geometry_is_scaled_to_video_circle() -> None:
    metrics = calibrated_angular_trajectory_metrics(
        50,
        0,
        100,
        50,
        video_center_x=50,
        video_center_y=50,
        video_fisheye_radius_px=50,
        image_rotation_degrees=0,
        scientific_geometry=_EquidistantScientificGeometry,
    )

    assert metrics["trajectory_angular_length_deg"] == pytest.approx(90.0)
    assert metrics["trajectory_start_azimuth_deg"] == pytest.approx(0.0)
    assert metrics["trajectory_end_azimuth_deg"] == pytest.approx(90.0)
    assert metrics["trajectory_start_elevation_deg"] == pytest.approx(0.0)
    assert metrics["trajectory_end_elevation_deg"] == pytest.approx(0.0)
    assert metrics["trajectory_sky_position_angle_deg"] == pytest.approx(90.0)
