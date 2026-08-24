"""Geometria angular para productos de trazas all-sky."""

from __future__ import annotations

import math


APPROXIMATE_TRAJECTORY_MODEL = "fisheye_equidistant_zenith_approximation_v1"
CALIBRATED_TRAJECTORY_MODEL = "scientific_pixel_geometry_adapted_to_video_v1"
TRAJECTORY_MODEL = APPROXIMATE_TRAJECTORY_MODEL


def _bearing_deg(x: float, y: float, center_x: float, center_y: float) -> float:
    """Angulo horario de imagen: 0 arriba, 90 derecha, sin norte absoluto."""
    return math.degrees(math.atan2(x - center_x, center_y - y)) % 360.0


def _endpoint(
    x: float,
    y: float,
    center_x: float,
    center_y: float,
    horizon_radius_px: float,
) -> tuple[float, float, tuple[float, float, float]]:
    radius = math.hypot(x - center_x, y - center_y)
    zenith_deg = min(180.0, 90.0 * radius / max(horizon_radius_px, 1e-9))
    elevation_deg = 90.0 - zenith_deg
    bearing_deg = _bearing_deg(x, y, center_x, center_y)
    zenith = math.radians(zenith_deg)
    bearing = math.radians(bearing_deg)
    unit = (
        math.sin(zenith) * math.sin(bearing),
        math.sin(zenith) * math.cos(bearing),
        math.cos(zenith),
    )
    return elevation_deg, bearing_deg, unit


def angular_trajectory_metrics(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    center_x: float,
    center_y: float,
    horizon_radius_px: float,
    image_rotation_degrees: float = 0.0,
) -> dict[str, float | str]:
    """Devuelve longitud esferica y geometria de los extremos de una traza."""
    elevation_1, bearing_1, vector_1 = _endpoint(
        x1, y1, center_x, center_y, horizon_radius_px
    )
    elevation_2, bearing_2, vector_2 = _endpoint(
        x2, y2, center_x, center_y, horizon_radius_px
    )
    dot = sum(left * right for left, right in zip(vector_1, vector_2))
    angular_length = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
    pixel_length = math.hypot(x2 - x1, y2 - y1)
    position_angle_raw = math.degrees(math.atan2(x2 - x1, y1 - y2)) % 360.0
    return {
        "trajectory_model": APPROXIMATE_TRAJECTORY_MODEL,
        "trajectory_calibration_source": "video_circle_equidistant_fallback",
        "trajectory_center_x_px": round(float(center_x), 3),
        "trajectory_center_y_px": round(float(center_y), 3),
        "trajectory_horizon_radius_px": round(float(horizon_radius_px), 3),
        "trajectory_pixel_length_px": round(pixel_length, 3),
        "trajectory_angular_length_deg": round(angular_length, 4),
        "trajectory_start_elevation_deg": round(elevation_1, 3),
        "trajectory_end_elevation_deg": round(elevation_2, 3),
        "trajectory_start_sensor_bearing_deg": round(bearing_1, 3),
        "trajectory_end_sensor_bearing_deg": round(bearing_2, 3),
        "trajectory_start_azimuth_deg": 0.0,
        "trajectory_end_azimuth_deg": 0.0,
        "trajectory_midpoint_azimuth_deg": 0.0,
        "trajectory_midpoint_elevation_deg": round(
            (elevation_1 + elevation_2) / 2.0, 3
        ),
        "trajectory_sky_position_angle_deg": 0.0,
        "trajectory_position_angle_raw_deg": round(position_angle_raw, 3),
        "trajectory_position_angle_aligned_deg": round(
            (position_angle_raw - image_rotation_degrees) % 360.0, 3
        ),
    }


def _video_to_scientific_pixel(
    x: float,
    y: float,
    *,
    video_center_x: float,
    video_center_y: float,
    video_fisheye_radius_px: float,
    image_rotation_degrees: float,
    scientific_center_x: float,
    scientific_center_y: float,
    scientific_fisheye_radius_px: float,
) -> tuple[float, float]:
    """Trasladar un pixel de video crudo al encuadre cientifico calibrado."""
    scale = float(scientific_fisheye_radius_px) / max(
        float(video_fisheye_radius_px), 1e-9
    )
    dx = (float(x) - float(video_center_x)) * scale
    dy = (float(y) - float(video_center_y)) * scale
    angle = math.radians(float(image_rotation_degrees))
    cosine = math.cos(angle)
    sine = math.sin(angle)
    # Misma convencion que cv2.getRotationMatrix2D(), usada para las fotos.
    rotated_x = cosine * dx + sine * dy
    rotated_y = -sine * dx + cosine * dy
    return (
        float(scientific_center_x) + rotated_x,
        float(scientific_center_y) + rotated_y,
    )


def _horizontal_unit(azimuth_deg: float, elevation_deg: float):
    azimuth = math.radians(float(azimuth_deg))
    elevation = math.radians(float(elevation_deg))
    return (
        math.cos(elevation) * math.sin(azimuth),
        math.cos(elevation) * math.cos(azimuth),
        math.sin(elevation),
    )


def _circular_mean_deg(left_deg: float, right_deg: float) -> float:
    left = math.radians(left_deg)
    right = math.radians(right_deg)
    return (
        math.degrees(
            math.atan2(
                math.sin(left) + math.sin(right), math.cos(left) + math.cos(right)
            )
        )
        % 360.0
    )


def _sky_position_angle_deg(
    start_azimuth_deg: float,
    start_elevation_deg: float,
    end_azimuth_deg: float,
    end_elevation_deg: float,
) -> float:
    """Rumbo inicial: 0 hacia cenit y 90 hacia azimut creciente."""
    start_azimuth = math.radians(start_azimuth_deg)
    start_elevation = math.radians(start_elevation_deg)
    end_azimuth = math.radians(end_azimuth_deg)
    end_elevation = math.radians(end_elevation_deg)
    delta_azimuth = end_azimuth - start_azimuth
    eastward = math.sin(delta_azimuth) * math.cos(end_elevation)
    zenithward = math.cos(start_elevation) * math.sin(end_elevation) - math.sin(
        start_elevation
    ) * math.cos(end_elevation) * math.cos(delta_azimuth)
    return math.degrees(math.atan2(eastward, zenithward)) % 360.0


def calibrated_angular_trajectory_metrics(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    video_center_x: float,
    video_center_y: float,
    video_fisheye_radius_px: float,
    image_rotation_degrees: float,
    scientific_geometry,
) -> dict[str, float | bool | str]:
    """Aplicar al video la calibracion angular de las imagenes cientificas."""
    scientific_radius = float(scientific_geometry.FISHEYE_RADIUS_PX)
    scientific_center_x = float(scientific_geometry.CX)
    scientific_center_y = float(scientific_geometry.CY)
    first_pixel = _video_to_scientific_pixel(
        x1,
        y1,
        video_center_x=video_center_x,
        video_center_y=video_center_y,
        video_fisheye_radius_px=video_fisheye_radius_px,
        image_rotation_degrees=image_rotation_degrees,
        scientific_center_x=scientific_center_x,
        scientific_center_y=scientific_center_y,
        scientific_fisheye_radius_px=scientific_radius,
    )
    second_pixel = _video_to_scientific_pixel(
        x2,
        y2,
        video_center_x=video_center_x,
        video_center_y=video_center_y,
        video_fisheye_radius_px=video_fisheye_radius_px,
        image_rotation_degrees=image_rotation_degrees,
        scientific_center_x=scientific_center_x,
        scientific_center_y=scientific_center_y,
        scientific_fisheye_radius_px=scientific_radius,
    )
    azimuth_1, elevation_1 = scientific_geometry.pixel_to_horizontal(*first_pixel)
    azimuth_2, elevation_2 = scientific_geometry.pixel_to_horizontal(*second_pixel)
    vector_1 = _horizontal_unit(azimuth_1, elevation_1)
    vector_2 = _horizontal_unit(azimuth_2, elevation_2)
    dot = sum(left * right for left, right in zip(vector_1, vector_2))
    angular_length = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
    pixel_length = math.hypot(x2 - x1, y2 - y1)
    bearing_1 = _bearing_deg(x1, y1, video_center_x, video_center_y)
    bearing_2 = _bearing_deg(x2, y2, video_center_x, video_center_y)
    position_angle_raw = math.degrees(math.atan2(x2 - x1, y1 - y2)) % 360.0
    return {
        "trajectory_model": CALIBRATED_TRAJECTORY_MODEL,
        "trajectory_calibration_source": "active_scientific_pixel_geometry",
        "trajectory_center_x_px": round(float(video_center_x), 3),
        "trajectory_center_y_px": round(float(video_center_y), 3),
        "trajectory_horizon_radius_px": round(float(video_fisheye_radius_px), 3),
        "trajectory_pixel_length_px": round(pixel_length, 3),
        "trajectory_angular_length_deg": round(angular_length, 4),
        "trajectory_start_elevation_deg": round(float(elevation_1), 3),
        "trajectory_end_elevation_deg": round(float(elevation_2), 3),
        "trajectory_start_sensor_bearing_deg": round(bearing_1, 3),
        "trajectory_end_sensor_bearing_deg": round(bearing_2, 3),
        "trajectory_start_azimuth_deg": round(float(azimuth_1) % 360.0, 3),
        "trajectory_end_azimuth_deg": round(float(azimuth_2) % 360.0, 3),
        "trajectory_midpoint_azimuth_deg": round(
            _circular_mean_deg(float(azimuth_1), float(azimuth_2)), 3
        ),
        "trajectory_midpoint_elevation_deg": round(
            (float(elevation_1) + float(elevation_2)) / 2.0, 3
        ),
        "trajectory_sky_position_angle_deg": round(
            _sky_position_angle_deg(
                float(azimuth_1),
                float(elevation_1),
                float(azimuth_2),
                float(elevation_2),
            ),
            3,
        ),
        "trajectory_position_angle_raw_deg": round(position_angle_raw, 3),
        "trajectory_position_angle_aligned_deg": round(
            (position_angle_raw - image_rotation_degrees) % 360.0, 3
        ),
    }


def apparent_speed_metrics(
    angular_length_deg: float,
    *,
    event_duration_s: float,
    timing_resolution_s: float,
    lower_bound: bool,
) -> dict[str, float | bool | str]:
    """Calcula velocidad angular y documenta la limitacion temporal."""
    duration = max(0.0, float(event_duration_s))
    speed = float(angular_length_deg) / duration if duration > 0 else 0.0
    if lower_bound:
        method = "angular_length_over_maximum_single_frame_exposure"
    else:
        method = "angular_length_over_detected_track_duration"
    return {
        "event_duration_s": round(duration, 4),
        "timing_resolution_s": round(max(0.0, float(timing_resolution_s)), 4),
        "apparent_angular_speed_deg_s": round(speed, 4),
        "apparent_angular_speed_is_lower_bound": bool(lower_bound),
        "apparent_angular_speed_method": method,
    }
