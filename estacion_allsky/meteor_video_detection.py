"""Simple temporal line detector for raw meteor-video fragments."""

from __future__ import annotations

import csv
import json
import logging
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from app import config
from app.modules.noches import NightPaths
from . import calibration_support
from .trajectory import (
    CALIBRATED_TRAJECTORY_MODEL,
    angular_trajectory_metrics,
    apparent_speed_metrics,
    calibrated_angular_trajectory_metrics,
)


logger = logging.getLogger("observatorio")


@dataclass
class VideoCandidate:
    source_video: str
    candidate_video: str
    timestamp: str
    event_type: str
    frame_index: int
    frame_time_s: float
    event_end_s: float
    detection_x1: int
    detection_y1: int
    detection_x2: int
    detection_y2: int
    debug_image: str
    score: float
    line_length_px: float
    line_width_px: float
    mean_temporal_excess: float
    threshold: int
    support: float
    local_area_px: float
    two_sided_support: float
    two_sided_mean_ratio: float
    track_strength_ratio: float
    track_monotonic_fraction: float
    track_corridor_density: float
    source_duration_s: float = 0.0
    clip_start_s: float = 0.0
    clip_end_s: float = 0.0
    clip_duration_s: float = 0.0
    clip_pre_margin_s: float = 0.0
    clip_post_margin_s: float = 0.0
    processed_width: int = 0
    processed_height: int = 0
    rotation_degrees: float = 0.0
    processing_status: str = "pending"
    processing_error: str = ""
    trajectory_image: str = ""
    source_fps: float = 0.0
    source_exposure_us: int = 0
    source_gain: float = 0.0
    event_start_timestamp: str = ""
    event_end_timestamp: str = ""
    event_duration_s: float = 0.0
    timing_resolution_s: float = 0.0
    trajectory_direction_known: bool = False
    trajectory_absolute_azimuth_calibrated: bool = False
    trajectory_model: str = ""
    trajectory_calibration_source: str = ""
    trajectory_center_x_px: float = 0.0
    trajectory_center_y_px: float = 0.0
    trajectory_horizon_radius_px: float = 0.0
    trajectory_pixel_length_px: float = 0.0
    trajectory_angular_length_deg: float = 0.0
    trajectory_start_elevation_deg: float = 0.0
    trajectory_end_elevation_deg: float = 0.0
    trajectory_start_sensor_bearing_deg: float = 0.0
    trajectory_end_sensor_bearing_deg: float = 0.0
    trajectory_start_azimuth_deg: float = 0.0
    trajectory_end_azimuth_deg: float = 0.0
    trajectory_midpoint_azimuth_deg: float = 0.0
    trajectory_midpoint_elevation_deg: float = 0.0
    trajectory_sky_position_angle_deg: float = 0.0
    trajectory_position_angle_raw_deg: float = 0.0
    trajectory_position_angle_aligned_deg: float = 0.0
    apparent_angular_speed_deg_s: float = 0.0
    apparent_angular_speed_is_lower_bound: bool = False
    apparent_angular_speed_method: str = ""


@dataclass(frozen=True)
class CandidateClipGeometry:
    center_x: int
    center_y: int
    radius: int
    side: int
    pad_left: int
    pad_top: int
    padded_width: int
    padded_height: int
    crop_x: int
    crop_y: int


TRAJECTORY_FIELDS = (
    "source_video",
    "candidate_video",
    "trajectory_image",
    "timestamp",
    "event_start_timestamp",
    "event_end_timestamp",
    "event_type",
    "source_fps",
    "source_exposure_us",
    "source_gain",
    "event_duration_s",
    "timing_resolution_s",
    "trajectory_direction_known",
    "trajectory_angular_length_deg",
    "apparent_angular_speed_deg_s",
    "apparent_angular_speed_is_lower_bound",
    "apparent_angular_speed_method",
    "trajectory_start_elevation_deg",
    "trajectory_end_elevation_deg",
    "trajectory_start_azimuth_deg",
    "trajectory_end_azimuth_deg",
    "trajectory_midpoint_azimuth_deg",
    "trajectory_midpoint_elevation_deg",
    "trajectory_sky_position_angle_deg",
    "trajectory_start_sensor_bearing_deg",
    "trajectory_end_sensor_bearing_deg",
    "trajectory_position_angle_aligned_deg",
    "trajectory_absolute_azimuth_calibrated",
    "trajectory_model",
    "trajectory_calibration_source",
)


def _timestamp_for_video(path: Path) -> datetime | None:
    try:
        return datetime.strptime(path.stem.removeprefix("video_"), "%Y%m%d_%H%M%S")
    except ValueError:
        return None


@lru_cache(maxsize=32)
def _video_diagnostic_index(night_root: Path) -> dict[str, dict[str, str]]:
    diagnostic_names = tuple(
        dict.fromkeys(
            (
                config.METEOR_VIDEO_DIAGNOSTIC_FILENAME,
                "diagnostico_videos_meteoros.csv",
            )
        )
    )
    candidates = [
        night_root / "datos" / diagnostic_name for diagnostic_name in diagnostic_names
    ]
    candidates.extend(
        night_root / folder / diagnostic_name
        for folder in (
            config.METEOR_VIDEO_OPERATION_ROOT_NAME,
            *config.METEOR_VIDEO_LEGACY_ROOT_NAMES,
        )
        for diagnostic_name in diagnostic_names
    )
    diagnostic_path = next((path for path in candidates if path.is_file()), None)
    if diagnostic_path is None:
        return {}
    try:
        with diagnostic_path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
    except OSError:
        return {}
    return {
        Path(row.get("video_path", "")).name: row
        for row in rows
        if row.get("video_path")
    }


def _video_diagnostic_metadata(night_root: Path, source_video: str) -> dict[str, str]:
    return _video_diagnostic_index(night_root.resolve()).get(source_video, {})


@lru_cache(maxsize=1)
def _active_trajectory_geometry():
    """Load the scientific solution once, keeping detection fail-safe."""
    try:
        geometry, geometry_path = calibration_support._load_geometry()
        if not hasattr(geometry, "pixel_to_horizontal"):
            raise RuntimeError("falta pixel_to_horizontal()")
    except Exception as exc:
        logger.warning(
            "Trayectorias de video sin calibracion absoluta; se usa la "
            "aproximacion equidistante: %s",
            exc,
        )
        return None
    logger.info(
        "Calibracion geometrica cientifica aplicada a trayectorias de video: %s",
        geometry_path,
    )
    return geometry


@lru_cache(maxsize=4)
def _video_mask(height: int, width: int) -> np.ndarray:
    """Apply the video-specific fisheye geometry and exclude low elevations."""
    mask = np.zeros((height, width), dtype=np.uint8)
    center = (
        int(round(width * config.METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION)),
        int(round(height * config.METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION)),
    )
    horizon_radius = (
        min(width, height) * config.METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION
    )
    # The lens is sufficiently close to equidistant for this operational mask:
    # radius is proportional to zenith angle (90 degrees at the horizon).
    elevation_fraction = np.clip(
        (90.0 - config.METEOR_VIDEO_DETECTION_MIN_ELEVATION_DEG) / 90.0,
        0.0,
        1.0,
    )
    radius = int(round(horizon_radius * elevation_fraction))
    cv2.circle(mask, center, max(1, radius), 255, -1)
    return mask.astype(bool)


def _source_video_paths(paths: NightPaths) -> list[Path]:
    """Read the new raw folder first, then legacy folders without duplicates."""
    directories = [
        paths.root / config.METEOR_VIDEO_OPERATION_ROOT_NAME,
        *(paths.root / name for name in config.METEOR_VIDEO_LEGACY_ROOT_NAMES),
    ]
    by_name: dict[str, Path] = {}
    for directory in directories:
        if not directory.is_dir():
            continue
        for video_path in sorted(directory.glob("video_*.mp4")):
            if video_path.name.endswith(".partial.mp4"):
                continue
            by_name.setdefault(video_path.name, video_path)
    return [by_name[name] for name in sorted(by_name)]


def _commit_candidate_directory(staging_dir: Path, output_dir: Path) -> None:
    """Swap a complete reanalysis into place while preserving the old result on error."""
    backup_dir = output_dir.with_name(f".{output_dir.name}.backup")
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    if output_dir.exists():
        output_dir.replace(backup_dir)
    try:
        staging_dir.replace(output_dir)
    except Exception:
        if backup_dir.exists() and not output_dir.exists():
            backup_dir.replace(output_dir)
        raise
    if backup_dir.exists():
        shutil.rmtree(backup_dir)


def _resize_gray(frame: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    target_width = min(width, config.METEOR_VIDEO_DETECTION_WORK_WIDTH)
    target_height = max(2, int(round(height * target_width / width)))
    if (width, height) == (target_width, target_height):
        return gray
    return cv2.resize(gray, (target_width, target_height), interpolation=cv2.INTER_AREA)


def _threshold(residual: np.ndarray, mask: np.ndarray) -> int:
    values = residual[mask]
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    return max(
        config.METEOR_VIDEO_DETECTION_MIN_EXCESS,
        int(round(median + config.METEOR_VIDEO_DETECTION_MAD_SIGMA * 1.4826 * mad)),
    )


def _line_samples(
    line: tuple[int, int, int, int], width: int, height: int
) -> tuple[np.ndarray, np.ndarray]:
    x1, y1, x2, y2 = line
    count = max(8, int(np.hypot(x2 - x1, y2 - y1) * 1.5))
    return (
        np.clip(np.rint(np.linspace(x1, x2, count)).astype(int), 0, width - 1),
        np.clip(np.rint(np.linspace(y1, y2, count)).astype(int), 0, height - 1),
    )


def _slow_track_temporal_quality(
    residuals: np.ndarray,
    binary_peak: np.ndarray,
    mask: np.ndarray,
    line: tuple[int, int, int, int],
    threshold: int,
    length: float,
) -> tuple[float, float, float]:
    """Measure point strength, monotonic motion and cloud density on a path."""
    height, width = mask.shape
    x1, y1, x2, y2 = line
    corridor = np.zeros((height, width), dtype=np.uint8)
    corridor_width = max(3, int(round(width / 64.0)))
    cv2.line(corridor, (x1, y1), (x2, y2), 255, corridor_width)
    corridor_mask = (corridor > 0) & mask
    corridor_density = float(
        np.count_nonzero((binary_peak > 0) & corridor_mask) / max(length, 1.0)
    )
    ys, xs = np.where(corridor_mask)
    if xs.size == 0:
        return 0.0, 0.0, corridor_density

    direction_x = float(x2 - x1)
    direction_y = float(y2 - y1)
    norm_squared = max(direction_x * direction_x + direction_y * direction_y, 1.0)
    frame_indices: list[int] = []
    positions: list[float] = []
    strengths: list[float] = []
    for frame_index, residual in enumerate(residuals):
        values = residual[ys, xs]
        best_index = int(np.argmax(values))
        strength = float(values[best_index])
        if strength < threshold:
            continue
        x, y = int(xs[best_index]), int(ys[best_index])
        position = (
            ((x - x1) * direction_x + (y - y1) * direction_y) / norm_squared * length
        )
        frame_indices.append(frame_index)
        positions.append(float(position))
        strengths.append(strength)
    if len(frame_indices) < 2:
        return 0.0, 0.0, corridor_density

    correlation = float(np.corrcoef(frame_indices, positions)[0, 1])
    if not np.isfinite(correlation):
        correlation = 0.0
    differences = np.diff(np.asarray(positions, dtype=np.float32))
    moving = np.abs(differences) >= 0.25
    if np.any(moving):
        direction_sign = 1.0 if correlation >= 0.0 else -1.0
        monotonic_fraction = float(np.mean(direction_sign * differences[moving] > 0.0))
    else:
        monotonic_fraction = 0.0
    strength_ratio = float(np.median(strengths) / max(threshold, 1))
    return strength_ratio, monotonic_fraction, corridor_density


def _best_trace(
    previous: np.ndarray,
    current: np.ndarray,
    following: np.ndarray,
) -> (
    tuple[
        float, tuple[int, int, int, int], float, float, float, int, float, float, float
    ]
    | None
):
    # Use the darker neighbour as reference. This deliberately favours
    # sensitivity: a trace spanning two consecutive frames is not cancelled.
    reference = np.minimum(previous, following)
    residual = cv2.subtract(current, reference)
    two_sided_residual = cv2.subtract(current, np.maximum(previous, following))
    mask = _video_mask(*current.shape)
    threshold = _threshold(residual, mask)
    binary = np.where((residual >= threshold) & mask, 255, 0).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(binary)
    if count <= 1:
        return None
    # Keep only compact components. This rejects broad cloud changes before
    # testing geometry and is much lighter than running Hough on every frame.
    allowed = np.zeros(len(stats), dtype=bool)
    areas = stats[:, cv2.CC_STAT_AREA]
    allowed[1:] = (areas[1:] >= 2) & (
        areas[1:] <= config.METEOR_VIDEO_DETECTION_MAX_COMPONENT_AREA
    )
    binary = np.where(allowed[labels], 255, 0).astype(np.uint8)
    active_pixels = int(np.count_nonzero(binary))
    if (
        active_pixels < config.METEOR_VIDEO_DETECTION_MIN_LINE_LENGTH // 2
        or active_pixels > config.METEOR_VIDEO_DETECTION_MAX_ACTIVE_PIXELS
    ):
        return None
    contours, _hierarchy = cv2.findContours(
        binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    if not contours or len(contours) > config.METEOR_VIDEO_DETECTION_MAX_HOUGH_SEGMENTS:
        return None
    height, width = current.shape
    best = None
    for contour in contours:
        if len(contour) < 3:
            continue
        rectangle = cv2.minAreaRect(contour)
        _center, (side_a, side_b), _angle = rectangle
        length, line_width = max(float(side_a), float(side_b)), min(
            float(side_a), float(side_b)
        )
        if (
            length < config.METEOR_VIDEO_DETECTION_MIN_LINE_LENGTH
            or line_width > config.METEOR_VIDEO_DETECTION_MAX_LINE_WIDTH
        ):
            continue
        points = contour.reshape(-1, 2).astype(np.float32)
        direction = cv2.fitLine(points, cv2.DIST_L2, 0, 0.01, 0.01).reshape(-1)
        vx, vy, x0, y0 = (float(value) for value in direction)
        projections = (points[:, 0] - x0) * vx + (points[:, 1] - y0) * vy
        low, high = float(np.min(projections)), float(np.max(projections))
        line = (
            int(round(np.clip(x0 + low * vx, 0, width - 1))),
            int(round(np.clip(y0 + low * vy, 0, height - 1))),
            int(round(np.clip(x0 + high * vx, 0, width - 1))),
            int(round(np.clip(y0 + high * vy, 0, height - 1))),
        )
        x1, y1, x2, y2 = line
        if not (mask[y1, x1] and mask[y2, x2]):
            continue
        xs, ys = _line_samples(line, width, height)
        values = residual[ys, xs]
        support = float(np.mean(values >= threshold))
        mean_excess = float(np.mean(values))
        if (
            support < config.METEOR_VIDEO_DETECTION_MIN_SUPPORT
            or mean_excess < threshold * 1.1
        ):
            continue
        two_sided_values = two_sided_residual[ys, xs]
        two_sided_support = float(np.mean(two_sided_values >= threshold))
        two_sided_mean_ratio = float(np.mean(two_sided_values) / max(threshold, 1))
        if (
            two_sided_support < config.METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_SUPPORT
            or two_sided_mean_ratio
            < config.METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_MEAN_RATIO
        ):
            continue
        score = length * (mean_excess / threshold) * support / (1.0 + line_width / 3.0)
        candidate = (
            score,
            line,
            length,
            line_width,
            mean_excess,
            threshold,
            support,
            two_sided_support,
            two_sided_mean_ratio,
        )
        if best is None or score > best[0]:
            best = candidate
    return best


def _best_slow_track(
    frames: list[np.ndarray],
) -> (
    tuple[
        float,
        tuple[int, int, int, int],
        float,
        float,
        float,
        int,
        float,
        int,
        int,
        float,
        float,
        float,
        float,
    ]
    | None
):
    """Find a point source whose temporal maximum advances along a path."""
    if len(frames) < 8:
        return None
    stack = np.stack(frames).astype(np.int16)
    background = np.median(stack, axis=0)
    residuals = np.maximum(stack - background, 0)
    peak = np.max(residuals, axis=0).astype(np.uint8)
    mask = _video_mask(*peak.shape)
    threshold = max(
        config.METEOR_VIDEO_DETECTION_SLOW_MIN_EXCESS,
        _threshold(peak, mask),
    )
    binary = np.where((peak >= threshold) & mask, 255, 0).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    lines = cv2.HoughLinesP(
        binary,
        1,
        np.pi / 180.0,
        threshold=10,
        minLineLength=config.METEOR_VIDEO_DETECTION_SLOW_MIN_PATH_LENGTH,
        maxLineGap=5,
    )
    if lines is None:
        return None
    height, width = peak.shape
    best = None
    # OpenCV devuelve ``(N, 1, 4)`` en unas versiones y ``(N, 4)`` en otras.
    # Normalizar evita que ``[:, 0]`` convierta cada linea en un escalar en la
    # version instalada en Raspberry Pi.
    normalized_lines = np.asarray(lines).reshape(-1, 4)
    for raw_line in normalized_lines[
        : config.METEOR_VIDEO_DETECTION_MAX_HOUGH_SEGMENTS
    ]:
        line = tuple(int(value) for value in raw_line)
        x1, y1, x2, y2 = line
        length = float(np.hypot(x2 - x1, y2 - y1))
        if length < config.METEOR_VIDEO_DETECTION_SLOW_MIN_PATH_LENGTH:
            continue
        xs, ys = _line_samples(line, width, height)
        times: list[int] = []
        strengths: list[float] = []
        for x, y in zip(xs, ys):
            neighbourhood = residuals[
                :, max(0, y - 1) : min(height, y + 2), max(0, x - 1) : min(width, x + 2)
            ]
            per_frame = np.max(neighbourhood, axis=(1, 2))
            times.append(int(np.argmax(per_frame)))
            strengths.append(float(np.max(per_frame)))
        times_array = np.asarray(times)
        strengths_array = np.asarray(strengths)
        good = strengths_array >= threshold
        if int(np.count_nonzero(good)) < max(6, len(xs) // 2):
            continue
        positions = np.arange(len(xs), dtype=np.float32)[good]
        event_times = times_array[good].astype(np.float32)
        time_span = int(round(float(np.ptp(event_times))))
        if time_span < config.METEOR_VIDEO_DETECTION_SLOW_MIN_TIME_SPAN_FRAMES:
            continue
        correlation = float(np.corrcoef(positions, event_times)[0, 1])
        if (
            not np.isfinite(correlation)
            or abs(correlation) < config.METEOR_VIDEO_DETECTION_SLOW_MIN_CORRELATION
        ):
            continue
        frames_per_pixel = time_span / max(length, 1.0)
        if not (
            config.METEOR_VIDEO_DETECTION_SLOW_MIN_FRAMES_PER_PIXEL
            <= frames_per_pixel
            <= config.METEOR_VIDEO_DETECTION_SLOW_MAX_FRAMES_PER_PIXEL
        ):
            continue
        local_areas: list[int] = []
        for index in np.flatnonzero(good):
            x, y, event_frame = int(xs[index]), int(ys[index]), int(times_array[index])
            patch = residuals[
                event_frame,
                max(0, y - 7) : min(height, y + 8),
                max(0, x - 7) : min(width, x + 8),
            ]
            inner = residuals[
                event_frame,
                max(0, y - 1) : min(height, y + 2),
                max(0, x - 1) : min(width, x + 2),
            ]
            peak_value = float(np.max(inner)) if inner.size else 0.0
            local_areas.append(
                int(np.count_nonzero(patch >= max(threshold, peak_value * 0.5)))
            )
        local_area = float(np.median(local_areas)) if local_areas else float("inf")
        if local_area > config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_LOCAL_AREA:
            continue
        start_frame = int(np.min(event_times))
        end_frame = int(np.max(event_times))
        mean_excess = float(np.mean(strengths_array[good]))
        support = float(np.mean(good))
        score = length * abs(correlation) * support * (mean_excess / threshold)
        (
            track_strength_ratio,
            monotonic_fraction,
            corridor_density,
        ) = _slow_track_temporal_quality(
            residuals,
            binary,
            mask,
            line,
            threshold,
            length,
        )
        standard_track = (
            local_area <= config.METEOR_VIDEO_DETECTION_SLOW_MAX_LOCAL_AREA
            and score >= config.METEOR_VIDEO_DETECTION_SLOW_MIN_SCORE
            and track_strength_ratio
            >= config.METEOR_VIDEO_DETECTION_SLOW_MIN_TRACK_STRENGTH_RATIO
            and monotonic_fraction
            >= config.METEOR_VIDEO_DETECTION_SLOW_MIN_MONOTONIC_FRACTION
            and corridor_density
            <= config.METEOR_VIDEO_DETECTION_SLOW_MAX_CORRIDOR_DENSITY
        )
        coherent_track = (
            score >= config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_SCORE
            and abs(correlation)
            >= config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_CORRELATION
            and track_strength_ratio
            >= config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_TRACK_STRENGTH_RATIO
            and monotonic_fraction
            >= config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_MONOTONIC_FRACTION
            and corridor_density
            <= config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_CORRIDOR_DENSITY
        )
        if not (standard_track or coherent_track):
            continue
        ordered_line = line if correlation > 0 else (x2, y2, x1, y1)
        candidate = (
            score,
            ordered_line,
            length,
            max(1.0, float(np.sqrt(local_area))),
            mean_excess,
            threshold,
            support,
            start_frame,
            end_frame,
            local_area,
            track_strength_ratio,
            monotonic_fraction,
            corridor_density,
        )
        if best is None or score > best[0]:
            best = candidate
    return best


def _read_frame(capture: cv2.VideoCapture) -> np.ndarray | None:
    ok, frame = capture.read()
    return _resize_gray(frame) if ok and frame is not None else None


def _read_next_sample(capture: cv2.VideoCapture, stride: int) -> np.ndarray | None:
    """Skip undecoded frames between samples to keep morning processing bounded."""
    for _ in range(max(0, stride - 1)):
        if not capture.grab():
            return None
    return _read_frame(capture)


def _detect_video(video_path: Path) -> VideoCandidate | None:
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        return None
    fps = float(capture.get(cv2.CAP_PROP_FPS)) or float(config.METEOR_VIDEO_FPS)
    source_width = int(round(capture.get(cv2.CAP_PROP_FRAME_WIDTH)))
    source_height = int(round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    stride = max(1, config.METEOR_VIDEO_DETECTION_FRAME_STRIDE)
    try:
        frames: list[np.ndarray] = []
        frame = _read_frame(capture)
        while frame is not None:
            frames.append(frame)
            frame = _read_next_sample(capture, stride)
    finally:
        capture.release()
    if len(frames) < 3:
        return None
    best_trace = None
    for sampled_index in range(1, len(frames) - 1):
        trace = _best_trace(
            frames[sampled_index - 1], frames[sampled_index], frames[sampled_index + 1]
        )
        if trace is not None and (best_trace is None or trace[0] > best_trace[1][0]):
            best_trace = (sampled_index, trace)
    slow_track = _best_slow_track(frames)
    timestamp = _timestamp_for_video(video_path)
    if best_trace is not None:
        sampled_index, trace = best_trace
        (
            score,
            line,
            length,
            line_width,
            mean_excess,
            threshold,
            support,
            two_sided_support,
            two_sided_mean_ratio,
        ) = trace
        start_sample = end_sample = sampled_index
        event_type = "transient_trace"
        local_area = 0.0
        track_strength_ratio = 0.0
        monotonic_fraction = 0.0
        corridor_density = 0.0
    elif slow_track is not None:
        (
            score,
            line,
            length,
            line_width,
            mean_excess,
            threshold,
            support,
            start_sample,
            end_sample,
            local_area,
            track_strength_ratio,
            monotonic_fraction,
            corridor_density,
        ) = slow_track
        event_type = "slow_moving_point"
        two_sided_support = 0.0
        two_sided_mean_ratio = 0.0
    else:
        return None
    work_height, work_width = frames[0].shape
    source_width = source_width or work_width
    source_height = source_height or work_height
    scale_x, scale_y = source_width / work_width, source_height / work_height
    detection_line = (
        int(round(line[0] * scale_x)),
        int(round(line[1] * scale_y)),
        int(round(line[2] * scale_x)),
        int(round(line[3] * scale_y)),
    )
    frame_index = start_sample * stride
    diagnostic = _video_diagnostic_metadata(video_path.parent.parent, video_path.name)
    candidate = VideoCandidate(
        source_video=video_path.name,
        candidate_video=video_path.name,
        timestamp=timestamp.isoformat() if timestamp is not None else "",
        event_type=event_type,
        frame_index=frame_index,
        frame_time_s=round(frame_index / fps, 3),
        event_end_s=round(end_sample * stride / fps, 3),
        detection_x1=detection_line[0],
        detection_y1=detection_line[1],
        detection_x2=detection_line[2],
        detection_y2=detection_line[3],
        debug_image="",
        score=round(score, 3),
        line_length_px=round(length, 3),
        line_width_px=round(line_width, 3),
        mean_temporal_excess=round(mean_excess, 3),
        threshold=threshold,
        support=round(support, 3),
        local_area_px=round(local_area, 3),
        two_sided_support=round(two_sided_support, 3),
        two_sided_mean_ratio=round(two_sided_mean_ratio, 3),
        track_strength_ratio=round(track_strength_ratio, 3),
        track_monotonic_fraction=round(monotonic_fraction, 3),
        track_corridor_density=round(corridor_density, 3),
    )
    _populate_trajectory_metrics(
        candidate,
        source_width,
        source_height,
        fps,
        stride,
        exposure_us=diagnostic.get("exposure_us"),
        gain=diagnostic.get("gain"),
        source_start_timestamp=diagnostic.get("segment_start"),
    )
    return candidate


def _populate_trajectory_metrics(
    candidate: VideoCandidate,
    source_width: int,
    source_height: int,
    fps: float,
    stride: int = 1,
    scientific_geometry=None,
    exposure_us=None,
    gain=None,
    source_start_timestamp: str | None = None,
) -> None:
    """Add calibrated sky geometry, with a fail-safe approximate fallback."""
    horizon_radius = (
        min(source_width, source_height)
        * config.METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION
    )
    center_x = source_width * config.METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION
    center_y = source_height * config.METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION
    active_geometry = scientific_geometry or _active_trajectory_geometry()
    try:
        if active_geometry is None:
            raise RuntimeError("calibracion cientifica no disponible")
        geometry = calibrated_angular_trajectory_metrics(
            candidate.detection_x1,
            candidate.detection_y1,
            candidate.detection_x2,
            candidate.detection_y2,
            video_center_x=center_x,
            video_center_y=center_y,
            video_fisheye_radius_px=horizon_radius,
            image_rotation_degrees=float(config.IMAGE_ROTATION_DEGREES),
            scientific_geometry=active_geometry,
        )
    except (AttributeError, RuntimeError, TypeError, ValueError):
        geometry = angular_trajectory_metrics(
            candidate.detection_x1,
            candidate.detection_y1,
            candidate.detection_x2,
            candidate.detection_y2,
            center_x=center_x,
            center_y=center_y,
            horizon_radius_px=horizon_radius,
            image_rotation_degrees=float(config.IMAGE_ROTATION_DEGREES),
        )
    direction_known = (
        candidate.event_type == "slow_moving_point"
        and candidate.event_end_s > candidate.frame_time_s
    )
    if not direction_known:
        geometry["trajectory_sky_position_angle_deg"] = round(
            float(geometry["trajectory_sky_position_angle_deg"]) % 180.0, 3
        )
    timing_resolution = max(float(stride) / max(fps, 1e-9), 0.0)
    try:
        measured_exposure_us = max(0, int(round(float(exposure_us))))
    except (TypeError, ValueError):
        measured_exposure_us = max(0, int(candidate.source_exposure_us))
    try:
        measured_gain = max(0.0, float(gain))
    except (TypeError, ValueError):
        measured_gain = max(0.0, float(candidate.source_gain))
    if direction_known:
        duration = candidate.event_end_s - candidate.frame_time_s
        lower_bound = False
    else:
        # rpicam-vid uses almost the full frame period. A streak can occupy
        # only part of that exposure, so length/exposure is a strict lower bound.
        duration = (
            measured_exposure_us / 1_000_000.0
            if measured_exposure_us > 0
            else max(0.001, 1.0 / max(fps, 1e-9) - 0.001)
        )
        lower_bound = True
    speed = apparent_speed_metrics(
        float(geometry["trajectory_angular_length_deg"]),
        event_duration_s=duration,
        timing_resolution_s=timing_resolution,
        lower_bound=lower_bound,
    )
    if lower_bound and measured_exposure_us > 0:
        speed[
            "apparent_angular_speed_method"
        ] = "angular_length_over_recorded_video_exposure"
    candidate.source_fps = round(float(fps), 4)
    candidate.source_exposure_us = measured_exposure_us
    candidate.source_gain = round(measured_gain, 4)
    candidate.trajectory_direction_known = direction_known
    candidate.trajectory_absolute_azimuth_calibrated = (
        geometry["trajectory_model"] == CALIBRATED_TRAJECTORY_MODEL
    )
    for key, value in {**geometry, **speed}.items():
        setattr(candidate, key, value)
    timestamp = None
    for raw_timestamp in (source_start_timestamp, candidate.timestamp):
        if not raw_timestamp:
            continue
        try:
            timestamp = datetime.fromisoformat(str(raw_timestamp))
            break
        except ValueError:
            continue
    if timestamp is None:
        timestamp = _timestamp_for_video(Path(candidate.source_video))
    if timestamp is not None:
        candidate.timestamp = timestamp.isoformat(timespec="milliseconds")
        candidate.event_start_timestamp = (
            timestamp + timedelta(seconds=candidate.frame_time_s)
        ).isoformat(timespec="milliseconds")
        end_offset_s = (
            candidate.event_end_s
            if direction_known
            else candidate.frame_time_s + duration
        )
        candidate.event_end_timestamp = (
            timestamp + timedelta(seconds=end_offset_s)
        ).isoformat(timespec="milliseconds")


def _mask_geometry(height: int, width: int) -> tuple[tuple[int, int], int]:
    center = (
        int(round(width * config.METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION)),
        int(round(height * config.METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION)),
    )
    horizon_radius = (
        min(width, height) * config.METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION
    )
    elevation_fraction = np.clip(
        (90.0 - config.METEOR_VIDEO_DETECTION_MIN_ELEVATION_DEG) / 90.0, 0.0, 1.0
    )
    return center, int(round(horizon_radius * elevation_fraction))


def _video_properties(video_path: Path) -> tuple[float, int, int, float]:
    """Return fps, width, height and duration using the decoder already required."""
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError(f"No se pudo abrir el video {video_path}")
    try:
        fps = float(capture.get(cv2.CAP_PROP_FPS)) or float(config.METEOR_VIDEO_FPS)
        width = int(round(capture.get(cv2.CAP_PROP_FRAME_WIDTH)))
        height = int(round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        frame_count = float(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    finally:
        capture.release()
    if width <= 0 or height <= 0 or fps <= 0:
        raise RuntimeError(f"Metadatos de video no validos en {video_path}")
    duration = max(0.0, frame_count / fps) if frame_count > 0 else 0.0
    return fps, width, height, duration


def _candidate_clip_geometry(width: int, height: int) -> CandidateClipGeometry:
    """Build a square crop around the calibrated raw-video fisheye circle.

    Padding is intentional. With the measured geometry the optical circle
    reaches slightly beyond the lower sensor edge; black padding reproduces
    the translation used before rotating and cropping scientific images.
    """
    if width <= 0 or height <= 0:
        raise ValueError("Las dimensiones del video deben ser positivas")
    center_x = int(round(width * config.METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION))
    center_y = int(round(height * config.METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION))
    radius = max(
        1,
        int(
            round(
                min(width, height) * config.METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION
            )
        ),
    )
    side = radius * 2
    left = center_x - radius
    top = center_y - radius
    right = left + side
    bottom = top + side
    pad_left = max(0, -left)
    pad_top = max(0, -top)
    pad_right = max(0, right - width)
    pad_bottom = max(0, bottom - height)
    return CandidateClipGeometry(
        center_x=center_x,
        center_y=center_y,
        radius=radius,
        side=side,
        pad_left=pad_left,
        pad_top=pad_top,
        padded_width=width + pad_left + pad_right,
        padded_height=height + pad_top + pad_bottom,
        crop_x=left + pad_left,
        crop_y=top + pad_top,
    )


def _candidate_clip_window(
    candidate: VideoCandidate,
    source_duration_s: float,
    pre_margin_s: float | None = None,
    post_margin_s: float | None = None,
) -> tuple[float, float]:
    """Return the bounded event window including review margins."""
    fast_event = candidate.event_type == "transient_trace"
    pre_margin = max(
        0.0,
        float(
            (
                config.METEOR_VIDEO_CANDIDATE_PRE_MARGIN_SEC
                + (
                    config.METEOR_VIDEO_CANDIDATE_FAST_EXTRA_PRE_MARGIN_SEC
                    if fast_event
                    else 0.0
                )
            )
            if pre_margin_s is None else pre_margin_s
        ),
    )
    post_margin = max(
        0.0,
        float(
            (
                config.METEOR_VIDEO_CANDIDATE_POST_MARGIN_SEC
                + (
                    config.METEOR_VIDEO_CANDIDATE_FAST_EXTRA_POST_MARGIN_SEC
                    if fast_event
                    else 0.0
                )
            )
            if post_margin_s is None else post_margin_s
        ),
    )
    event_start = max(
        0.0, min(float(candidate.frame_time_s), float(candidate.event_end_s))
    )
    event_end = max(
        event_start, float(candidate.frame_time_s), float(candidate.event_end_s)
    )
    clip_start = max(0.0, event_start - pre_margin)
    requested_end = event_end + post_margin
    if source_duration_s > 0:
        duration = float(source_duration_s)
        clip_start = min(clip_start, max(0.0, duration - 0.001))
        clip_end = min(duration, max(clip_start + 0.001, requested_end))
    else:
        clip_end = max(clip_start + 0.001, requested_end)
    return clip_start, clip_end


def _candidate_video_filter(geometry: CandidateClipGeometry) -> str:
    """Return the spatial FFmpeg filter in the cheapest lossless order."""
    filters = [
        (
            f"pad={geometry.padded_width}:{geometry.padded_height}:"
            f"{geometry.pad_left}:{geometry.pad_top}:color=black"
        ),
        f"crop={geometry.side}:{geometry.side}:{geometry.crop_x}:{geometry.crop_y}",
    ]
    photo_angle = float(config.IMAGE_ROTATION_DEGREES)
    if photo_angle != 0.0:
        # OpenCV and FFmpeg use opposite signs for their image-coordinate
        # rotation conventions. This produces the same visual orientation as
        # cv2.getRotationMatrix2D(..., IMAGE_ROTATION_DEGREES, ...).
        ffmpeg_angle = -photo_angle
        filters.append(f"rotate={ffmpeg_angle:.8f}*PI/180:ow=iw:oh=ih:c=black")
    filters.append("format=yuv420p")
    return ",".join(filters)


def _candidate_in_processed_geometry(
    candidate: VideoCandidate, source_width: int, source_height: int
) -> VideoCandidate:
    """Transform raw detection coordinates to the aligned candidate clip."""
    geometry = _candidate_clip_geometry(source_width, source_height)
    matrix = cv2.getRotationMatrix2D(
        (geometry.side / 2.0, geometry.side / 2.0),
        float(config.IMAGE_ROTATION_DEGREES),
        1.0,
    )

    def transform_point(x: float, y: float) -> tuple[int, int]:
        cropped = np.array(
            [
                x + geometry.pad_left - geometry.crop_x,
                y + geometry.pad_top - geometry.crop_y,
                1.0,
            ],
            dtype=np.float64,
        )
        transformed = matrix @ cropped
        return int(round(transformed[0])), int(round(transformed[1]))

    start = transform_point(candidate.detection_x1, candidate.detection_y1)
    end = transform_point(candidate.detection_x2, candidate.detection_y2)
    return replace(
        candidate,
        detection_x1=start[0],
        detection_y1=start[1],
        detection_x2=end[0],
        detection_y2=end[1],
        frame_time_s=max(0.0, candidate.frame_time_s - candidate.clip_start_s),
        event_end_s=max(0.0, candidate.event_end_s - candidate.clip_start_s),
    )


def _write_candidate_clip(
    source_path: Path,
    output_path: Path,
    candidate: VideoCandidate,
) -> None:
    """Trim and align one candidate, falling back to the complete raw MP4."""
    _fps, width, height, source_duration = _video_properties(source_path)
    geometry = _candidate_clip_geometry(width, height)
    clip_start, clip_end = _candidate_clip_window(candidate, source_duration)
    candidate.source_duration_s = round(source_duration, 3)
    candidate.clip_start_s = round(clip_start, 3)
    candidate.clip_end_s = round(clip_end, 3)
    candidate.clip_duration_s = round(clip_end - clip_start, 3)
    candidate.clip_pre_margin_s = round(
        max(0.0, candidate.frame_time_s - clip_start), 3
    )
    candidate.clip_post_margin_s = round(max(0.0, clip_end - candidate.event_end_s), 3)
    candidate.processed_width = geometry.side
    candidate.processed_height = geometry.side
    candidate.rotation_degrees = float(config.IMAGE_ROTATION_DEGREES)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not config.METEOR_VIDEO_CANDIDATE_PROCESSING_ENABLED:
        shutil.copy2(source_path, output_path)
        candidate.clip_start_s = 0.0
        candidate.clip_end_s = round(source_duration, 3)
        candidate.clip_duration_s = round(source_duration, 3)
        candidate.processed_width = width
        candidate.processed_height = height
        candidate.rotation_degrees = 0.0
        candidate.processing_status = "raw_copy_processing_disabled"
        return

    temporary_path = output_path.with_name(f"{output_path.stem}.processing.mp4")
    temporary_path.unlink(missing_ok=True)
    command = [
        config.FFMPEG_COMMAND,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{clip_start:.6f}",
        "-i",
        str(source_path),
        "-t",
        f"{clip_end - clip_start:.6f}",
        "-vf",
        _candidate_video_filter(geometry),
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        config.METEOR_VIDEO_CANDIDATE_PRESET,
        "-crf",
        str(config.METEOR_VIDEO_CANDIDATE_CRF),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(temporary_path),
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=max(1, int(config.METEOR_VIDEO_CANDIDATE_PROCESSING_TIMEOUT_SEC)),
        )
        if (
            result.returncode != 0
            or not temporary_path.is_file()
            or temporary_path.stat().st_size == 0
        ):
            diagnostic = (result.stderr or "ffmpeg no genero el clip").strip()
            raise RuntimeError(diagnostic)
        _out_fps, out_width, out_height, out_duration = _video_properties(
            temporary_path
        )
        temporary_path.replace(output_path)
        candidate.processed_width = out_width
        candidate.processed_height = out_height
        candidate.clip_duration_s = round(out_duration, 3)
        candidate.clip_end_s = round(min(clip_end, clip_start + out_duration), 3)
        candidate.clip_post_margin_s = round(
            max(0.0, candidate.clip_end_s - candidate.event_end_s), 3
        )
        candidate.processing_status = "processed"
        candidate.processing_error = ""
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        temporary_path.unlink(missing_ok=True)
        logger.warning(
            "Fallo procesando candidato de video %s; se conserva la copia cruda completa: %s",
            source_path.name,
            exc,
        )
        shutil.copy2(source_path, output_path)
        candidate.clip_start_s = 0.0
        candidate.clip_end_s = round(source_duration, 3)
        candidate.clip_duration_s = round(source_duration, 3)
        candidate.clip_pre_margin_s = round(candidate.frame_time_s, 3)
        candidate.clip_post_margin_s = round(
            max(0.0, source_duration - candidate.event_end_s), 3
        )
        candidate.processed_width = width
        candidate.processed_height = height
        candidate.rotation_degrees = 0.0
        candidate.processing_status = "raw_fallback"
        candidate.processing_error = str(exc).strip()[-1000:]


def _candidate_position(
    candidate: VideoCandidate, sample_time: float
) -> tuple[int, int]:
    if (
        candidate.event_type == "slow_moving_point"
        and candidate.event_end_s > candidate.frame_time_s
    ):
        fraction = np.clip(
            (sample_time - candidate.frame_time_s)
            / (candidate.event_end_s - candidate.frame_time_s),
            0.0,
            1.0,
        )
    else:
        fraction = 0.5
    return (
        int(
            round(
                candidate.detection_x1
                + fraction * (candidate.detection_x2 - candidate.detection_x1)
            )
        ),
        int(
            round(
                candidate.detection_y1
                + fraction * (candidate.detection_y2 - candidate.detection_y1)
            )
        ),
    )


def _crop_bounds(
    candidate: VideoCandidate, width: int, height: int
) -> tuple[int, int, int, int]:
    center_x = (candidate.detection_x1 + candidate.detection_x2) / 2.0
    center_y = (candidate.detection_y1 + candidate.detection_y2) / 2.0
    crop_width = max(
        240.0, abs(candidate.detection_x2 - candidate.detection_x1) + 160.0
    )
    crop_height = max(
        180.0, abs(candidate.detection_y2 - candidate.detection_y1) + 160.0
    )
    if crop_width / crop_height < 4.0 / 3.0:
        crop_width = crop_height * 4.0 / 3.0
    else:
        crop_height = crop_width * 3.0 / 4.0
    crop_width, crop_height = min(crop_width, width), min(crop_height, height)
    left = int(round(np.clip(center_x - crop_width / 2.0, 0, width - crop_width)))
    top = int(round(np.clip(center_y - crop_height / 2.0, 0, height - crop_height)))
    return left, top, int(round(left + crop_width)), int(round(top + crop_height))


def _draw_trajectory(
    frame: np.ndarray,
    candidate: VideoCandidate,
    *,
    include_text: bool,
) -> np.ndarray:
    """Draw a thin trajectory overlay while leaving the luminous trace visible."""
    annotated = frame.copy()
    start = (int(candidate.detection_x1), int(candidate.detection_y1))
    end = (int(candidate.detection_x2), int(candidate.detection_y2))
    overlay = annotated.copy()
    if candidate.trajectory_direction_known:
        cv2.arrowedLine(
            overlay, start, end, (255, 220, 0), 2, cv2.LINE_AA, tipLength=0.06
        )
        cv2.circle(overlay, start, 8, (60, 220, 60), 2, cv2.LINE_AA)
        cv2.circle(overlay, end, 8, (220, 60, 220), 2, cv2.LINE_AA)
    else:
        cv2.line(overlay, start, end, (255, 220, 0), 2, cv2.LINE_AA)
        cv2.circle(overlay, start, 7, (0, 180, 255), 2, cv2.LINE_AA)
        cv2.circle(overlay, end, 7, (0, 180, 255), 2, cv2.LINE_AA)
    annotated = cv2.addWeighted(overlay, 0.72, annotated, 0.28, 0.0)
    if not include_text:
        return annotated

    speed_prefix = ">= " if candidate.apparent_angular_speed_is_lower_bound else ""
    direction_text = (
        "direccion temporal conocida"
        if candidate.trajectory_direction_known
        else "sentido no resoluble en un solo fotograma"
    )
    if candidate.trajectory_absolute_azimuth_calibrated:
        angular_position = (
            f"azimut extremos={candidate.trajectory_start_azimuth_deg:.1f}/"
            f"{candidate.trajectory_end_azimuth_deg:.1f} deg"
        )
        if candidate.trajectory_direction_known:
            path_orientation = (
                f"rumbo cielo={candidate.trajectory_sky_position_angle_deg:.1f} deg "
                "(0=cenit, 90=azimut creciente)"
            )
        else:
            path_orientation = (
                f"orientacion cielo={candidate.trajectory_sky_position_angle_deg:.1f} deg "
                "(modulo 180; sentido no resuelto)"
            )
    else:
        angular_position = "azimut absoluto no disponible"
        path_orientation = f"angulo en imagen={candidate.trajectory_position_angle_aligned_deg:.1f} deg"
    exposure_text = (
        f"{candidate.source_exposure_us / 1000.0:.1f} ms"
        if candidate.source_exposure_us > 0
        else "N/D"
    )
    gain_text = f"{candidate.source_gain:.1f}" if candidate.source_gain > 0 else "N/D"
    lines = [
        f"{candidate.source_video} | {candidate.event_type}",
        (
            f"trayectoria={candidate.trajectory_angular_length_deg:.3f} deg | "
            f"velocidad aparente={speed_prefix}"
            f"{candidate.apparent_angular_speed_deg_s:.3f} deg/s"
        ),
        (
            f"duracion={candidate.event_duration_s:.3f} s | "
            f"resolucion temporal={candidate.timing_resolution_s:.3f} s | {direction_text}"
        ),
        (
            f"captura={candidate.source_fps:.3f} fps | "
            f"exposicion={exposure_text} | ganancia={gain_text}"
        ),
        (
            f"elevacion extremos={candidate.trajectory_start_elevation_deg:.1f}/"
            f"{candidate.trajectory_end_elevation_deg:.1f} deg | "
            f"{angular_position}"
        ),
        path_orientation,
    ]
    panel_height = 30 + 29 * len(lines)
    trajectory_midpoint_y = (start[1] + end[1]) / 2.0
    panel_top = (
        annotated.shape[0] - panel_height
        if trajectory_midpoint_y < annotated.shape[0] / 2.0
        else 0
    )
    shade = annotated.copy()
    cv2.rectangle(
        shade,
        (0, panel_top),
        (annotated.shape[1], panel_top + panel_height),
        (0, 0, 0),
        -1,
    )
    annotated = cv2.addWeighted(shade, 0.72, annotated, 0.28, 0.0)
    for index, text in enumerate(lines):
        cv2.putText(
            annotated,
            text,
            (16, panel_top + 30 + index * 29),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
    return annotated


def _write_trajectory_product(
    video_path: Path,
    candidate: VideoCandidate,
    trajectory_dir: Path,
) -> Path | None:
    """Save a representative source frame with trajectory and angular metrics."""
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        return None
    sample_time = (
        (candidate.frame_time_s + candidate.event_end_s) / 2.0
        if candidate.trajectory_direction_known
        else candidate.frame_time_s
    )
    try:
        capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, sample_time) * 1000.0)
        ok, frame = capture.read()
    finally:
        capture.release()
    if not ok or frame is None:
        return None
    annotated = _draw_trajectory(frame, candidate, include_text=True)
    trajectory_dir.mkdir(parents=True, exist_ok=True)
    output_path = trajectory_dir / f"{video_path.stem}_trayectoria.jpg"
    if not cv2.imwrite(str(output_path), annotated, [cv2.IMWRITE_JPEG_QUALITY, 94]):
        return None
    return output_path


def _write_debug_montage(
    video_path: Path, candidate: VideoCandidate, debug_dir: Path
) -> Path | None:
    """Create one review image with three full frames, zooms and the search mask."""
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        return None
    fps = float(capture.get(cv2.CAP_PROP_FPS)) or float(config.METEOR_VIDEO_FPS)
    duration = float(capture.get(cv2.CAP_PROP_FRAME_COUNT)) / max(fps, 0.001)
    if (
        candidate.event_type == "slow_moving_point"
        and candidate.event_end_s > candidate.frame_time_s
    ):
        sample_times = [
            candidate.frame_time_s,
            (candidate.frame_time_s + candidate.event_end_s) / 2.0,
            candidate.event_end_s,
        ]
    else:
        step = 1.0 / max(fps, 0.001)
        sample_times = [
            candidate.frame_time_s - step,
            candidate.frame_time_s,
            candidate.frame_time_s + step,
        ]
    sample_times = [
        float(np.clip(value, 0.0, max(0.0, duration - 1.0 / fps)))
        for value in sample_times
    ]
    full_panels: list[np.ndarray] = []
    zoom_panels: list[np.ndarray] = []
    try:
        for sample_time in sample_times:
            capture.set(cv2.CAP_PROP_POS_MSEC, sample_time * 1000.0)
            ok, frame = capture.read()
            if not ok or frame is None:
                return None
            height, width = frame.shape[:2]
            mask = _video_mask(height, width)
            annotated = frame.copy()
            annotated[~mask] = (annotated[~mask].astype(np.float32) * 0.22).astype(
                np.uint8
            )
            center, radius = _mask_geometry(height, width)
            cv2.circle(annotated, center, radius, (0, 255, 255), 3)
            margin = max(20, int(round(min(width, height) * 0.025)))
            box_left = max(
                0, min(candidate.detection_x1, candidate.detection_x2) - margin
            )
            box_top = max(
                0, min(candidate.detection_y1, candidate.detection_y2) - margin
            )
            box_right = min(
                width - 1, max(candidate.detection_x1, candidate.detection_x2) + margin
            )
            box_bottom = min(
                height - 1, max(candidate.detection_y1, candidate.detection_y2) + margin
            )
            position = _candidate_position(candidate, sample_time)
            annotated = _draw_trajectory(annotated, candidate, include_text=False)
            cv2.rectangle(
                annotated, (box_left, box_top), (box_right, box_bottom), (0, 255, 0), 3
            )
            cv2.circle(annotated, position, 15, (0, 0, 255), 3)
            label = f"{sample_time:06.1f}s  {candidate.event_type}"
            cv2.rectangle(annotated, (0, 0), (width, 48), (0, 0, 0), -1)
            cv2.putText(
                annotated,
                label,
                (15, 34),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.9,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
            full_panels.append(
                cv2.resize(annotated, (640, 480), interpolation=cv2.INTER_AREA)
            )

            left, top, right, bottom = _crop_bounds(candidate, width, height)
            zoom = frame[top:bottom, left:right].copy()
            zoom = cv2.convertScaleAbs(zoom, alpha=1.8, beta=8)
            zoom_position = (position[0] - left, position[1] - top)
            zoom_box_a = (max(0, box_left - left), max(0, box_top - top))
            zoom_box_b = (
                min(right - left - 1, box_right - left),
                min(bottom - top - 1, box_bottom - top),
            )
            cv2.rectangle(zoom, zoom_box_a, zoom_box_b, (0, 255, 0), 3)
            cv2.circle(zoom, zoom_position, 15, (0, 0, 255), 3)
            cv2.putText(
                zoom,
                "AMPLIACION (contraste aumentado)",
                (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 255),
                2,
                cv2.LINE_AA,
            )
            zoom_panels.append(
                cv2.resize(zoom, (640, 480), interpolation=cv2.INTER_CUBIC)
            )
    finally:
        capture.release()
    montage = np.vstack((np.hstack(full_panels), np.hstack(zoom_panels)))
    debug_dir.mkdir(parents=True, exist_ok=True)
    output_path = debug_dir / f"{video_path.stem}_debug.jpg"
    if not cv2.imwrite(str(output_path), montage, [cv2.IMWRITE_JPEG_QUALITY, 90]):
        return None
    return output_path


def detect_videos_night(
    paths: NightPaths,
    force: bool = False,
    progress_callback: Callable[[int, int, Path, int], None] | None = None,
) -> tuple[list[VideoCandidate], Path]:
    """Detect raw videos and create short, aligned candidate clips for review."""
    output_dir = paths.meteor_candidates / "videos"
    marker = output_dir / "deteccion_videos_meteoros.ok"
    if marker.exists() and not force:
        return [], output_dir
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = output_dir.with_name(f".{output_dir.name}.staging")
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True)
    candidates: list[VideoCandidate] = []
    video_paths = _source_video_paths(paths)
    try:
        for completed, video_path in enumerate(video_paths, start=1):
            candidate = _detect_video(video_path)
            if candidate is not None:
                _write_candidate_clip(
                    video_path,
                    staging_dir / candidate.candidate_video,
                    candidate,
                )
                trajectory_video = video_path
                trajectory_candidate = candidate
                if candidate.processing_status == "processed":
                    _fps, source_width, source_height, _duration = _video_properties(
                        video_path
                    )
                    trajectory_video = staging_dir / candidate.candidate_video
                    trajectory_candidate = _candidate_in_processed_geometry(
                        candidate, source_width, source_height
                    )
                trajectory_path = _write_trajectory_product(
                    trajectory_video,
                    trajectory_candidate,
                    staging_dir / "trayectorias",
                )
                if trajectory_path is not None:
                    candidate.trajectory_image = str(
                        Path("trayectorias") / trajectory_path.name
                    )
                debug_path = _write_debug_montage(
                    video_path, candidate, staging_dir / "debug"
                )
                if debug_path is not None:
                    candidate.debug_image = str(Path("debug") / debug_path.name)
                candidates.append(candidate)
            if progress_callback is not None:
                progress_callback(
                    completed, len(video_paths), video_path, len(candidates)
                )
        with (staging_dir / "candidatos_meteoros_video.csv").open(
            "w", newline="", encoding="utf-8"
        ) as handle:
            writer = csv.DictWriter(
                handle, fieldnames=VideoCandidate.__annotations__.keys()
            )
            writer.writeheader()
            writer.writerows(asdict(candidate) for candidate in candidates)
        with (staging_dir / "trayectorias_meteoros_video.csv").open(
            "w", newline="", encoding="utf-8"
        ) as handle:
            writer = csv.DictWriter(handle, fieldnames=TRAJECTORY_FIELDS)
            writer.writeheader()
            writer.writerows(
                {field: getattr(candidate, field) for field in TRAJECTORY_FIELDS}
                for candidate in candidates
            )
        tracked_speeds = [
            candidate.apparent_angular_speed_deg_s
            for candidate in candidates
            if not candidate.apparent_angular_speed_is_lower_bound
        ]
        lower_bound_speeds = [
            candidate.apparent_angular_speed_deg_s
            for candidate in candidates
            if candidate.apparent_angular_speed_is_lower_bound
        ]
        summary = {
            "night_id": paths.night_id,
            "candidate_count": len(candidates),
            "processed_candidate_count": sum(
                candidate.processing_status == "processed" for candidate in candidates
            ),
            "raw_fallback_count": sum(
                candidate.processing_status == "raw_fallback"
                for candidate in candidates
            ),
            "algorithm": "two_sided_transient_and_monotonic_compact_slow_point_v4",
            "moon_exclusion": False,
            "detection_uses_raw_video": True,
            "candidate_clip_processing_enabled": config.METEOR_VIDEO_CANDIDATE_PROCESSING_ENABLED,
            "candidate_clip_processing_order": [
                "temporal_trim",
                "fisheye_square_crop_with_black_padding",
                "rotation_matching_scientific_images",
                "h264_encoding",
            ],
            "candidate_clip_pre_margin_s": config.METEOR_VIDEO_CANDIDATE_PRE_MARGIN_SEC,
            "candidate_clip_post_margin_s": config.METEOR_VIDEO_CANDIDATE_POST_MARGIN_SEC,
            "candidate_clip_fast_extra_pre_margin_s": config.METEOR_VIDEO_CANDIDATE_FAST_EXTRA_PRE_MARGIN_SEC,
            "candidate_clip_fast_extra_post_margin_s": config.METEOR_VIDEO_CANDIDATE_FAST_EXTRA_POST_MARGIN_SEC,
            "candidate_clip_fast_effective_pre_margin_s": (
                config.METEOR_VIDEO_CANDIDATE_PRE_MARGIN_SEC
                + config.METEOR_VIDEO_CANDIDATE_FAST_EXTRA_PRE_MARGIN_SEC
            ),
            "candidate_clip_fast_effective_post_margin_s": (
                config.METEOR_VIDEO_CANDIDATE_POST_MARGIN_SEC
                + config.METEOR_VIDEO_CANDIDATE_FAST_EXTRA_POST_MARGIN_SEC
            ),
            "candidate_clip_rotation_degrees": config.IMAGE_ROTATION_DEGREES,
            "candidate_clip_crf": config.METEOR_VIDEO_CANDIDATE_CRF,
            "candidate_clip_preset": config.METEOR_VIDEO_CANDIDATE_PRESET,
            "rotation_applied": bool(
                config.METEOR_VIDEO_CANDIDATE_PROCESSING_ENABLED
                and float(config.IMAGE_ROTATION_DEGREES) != 0.0
            ),
            "video_mask_uses_photo_calibration": False,
            "video_mask_calibration_source": "manual_video_fisheye_calibrator",
            "minimum_elevation_deg": config.METEOR_VIDEO_DETECTION_MIN_ELEVATION_DEG,
            "video_mask_center_fraction": [
                config.METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION,
                config.METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION,
            ],
            "video_mask_horizon_radius_fraction": config.METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION,
            "feedback_calibrated_filters": {
                "minimum_two_sided_support": config.METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_SUPPORT,
                "minimum_two_sided_mean_ratio": config.METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_MEAN_RATIO,
                "slow_minimum_score": config.METEOR_VIDEO_DETECTION_SLOW_MIN_SCORE,
                "slow_minimum_track_strength_ratio": config.METEOR_VIDEO_DETECTION_SLOW_MIN_TRACK_STRENGTH_RATIO,
                "slow_minimum_monotonic_fraction": config.METEOR_VIDEO_DETECTION_SLOW_MIN_MONOTONIC_FRACTION,
                "slow_maximum_corridor_density": config.METEOR_VIDEO_DETECTION_SLOW_MAX_CORRIDOR_DENSITY,
                "slow_coherent_minimum_score": config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_SCORE,
                "slow_coherent_minimum_correlation": config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_CORRELATION,
                "slow_coherent_minimum_track_strength_ratio": config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_TRACK_STRENGTH_RATIO,
                "slow_coherent_minimum_monotonic_fraction": config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_MONOTONIC_FRACTION,
                "slow_coherent_maximum_local_area": config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_LOCAL_AREA,
                "slow_coherent_maximum_corridor_density": config.METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_CORRIDOR_DENSITY,
            },
            "debug_images": True,
            "trajectory_products": True,
            "trajectory_model": (
                candidates[0].trajectory_model
                if candidates
                else "fisheye_equidistant_zenith_approximation_v1"
            ),
            "absolute_azimuth_calibrated": bool(candidates)
            and all(
                candidate.trajectory_absolute_azimuth_calibrated
                for candidate in candidates
            ),
            "calibrated_trajectory_count": sum(
                candidate.trajectory_absolute_azimuth_calibrated
                for candidate in candidates
            ),
            "fallback_trajectory_count": sum(
                not candidate.trajectory_absolute_azimuth_calibrated
                for candidate in candidates
            ),
            "trajectory_candidate_count": len(candidates),
            "tracked_angular_speed_count": len(tracked_speeds),
            "lower_bound_angular_speed_count": len(lower_bound_speeds),
            "median_tracked_angular_speed_deg_s": (
                round(float(np.median(tracked_speeds)), 4) if tracked_speeds else None
            ),
            "median_lower_bound_angular_speed_deg_s": (
                round(float(np.median(lower_bound_speeds)), 4)
                if lower_bound_speeds
                else None
            ),
        }
        (staging_dir / "resumen_meteoros_video.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (staging_dir / "deteccion_videos_meteoros.ok").write_text(
            f"night_id={paths.night_id}\ncandidate_count={len(candidates)}\nstatus=completed\n",
            encoding="utf-8",
        )
        _commit_candidate_directory(staging_dir, output_dir)
    except Exception:
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        raise
    return candidates, output_dir
