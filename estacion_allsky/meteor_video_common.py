"""Utilidades compartidas por la grabacion automatica de video."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import cv2

from app import config
from .sensors import cpu as cpu_sensor


def validate_meteor_video_capture_config() -> None:
    if config.METEOR_VIDEO_FPS not in {1, 2, 5}:
        raise ValueError("METEOR_VIDEO_FPS debe ser uno de: 1, 2, 5")
    if config.METEOR_VIDEO_WIDTH <= 0 or config.METEOR_VIDEO_HEIGHT <= 0:
        raise ValueError("La resolucion de video debe ser positiva")
    if config.METEOR_VIDEO_ROTATION not in {0, 180}:
        raise ValueError("METEOR_VIDEO_ROTATION debe ser 0 o 180")
    if config.METEOR_VIDEO_ROI:
        try:
            x, y, width, height = (
                float(value) for value in config.METEOR_VIDEO_ROI.split(",")
            )
        except ValueError as error:
            raise ValueError(
                "METEOR_VIDEO_ROI debe tener cuatro valores x,y,ancho,alto"
            ) from error
        if (
            min(x, y, width, height) < 0
            or width <= 0
            or height <= 0
            or x + width > 1.0
            or y + height > 1.0
        ):
            raise ValueError(
                "METEOR_VIDEO_ROI debe permanecer dentro del sensor normalizado"
            )
    if config.METEOR_VIDEO_STOP_MARGIN_SEC < 1:
        raise ValueError("METEOR_VIDEO_STOP_MARGIN_SEC debe ser al menos 1")
    if config.METEOR_VIDEO_FINALIZE_RESERVE_SEC < 0:
        raise ValueError("METEOR_VIDEO_FINALIZE_RESERVE_SEC no puede ser negativo")
    if config.METEOR_VIDEO_PROCESS_TIMEOUT_GRACE_SEC < 0:
        raise ValueError(
            "METEOR_VIDEO_PROCESS_TIMEOUT_GRACE_SEC no puede ser negativo"
        )
    if config.METEOR_VIDEO_MIN_SEGMENT_SEC < 1:
        raise ValueError("METEOR_VIDEO_MIN_SEGMENT_SEC debe ser al menos 1")
    if config.METEOR_VIDEO_GAIN <= 0:
        raise ValueError("METEOR_VIDEO_GAIN debe ser mayor que cero")
    if config.METEOR_VIDEO_CODEC not in {"h264", "libav"}:
        raise ValueError("METEOR_VIDEO_CODEC debe ser 'h264' o 'libav'")


def max_exposure_for_fps(fps: int) -> int:
    return max(1, int(1_000_000 / fps) - 1_000)


def now() -> datetime:
    return datetime.now(ZoneInfo(config.TIMEZONE))


def to_csv(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(timespec="milliseconds")
    if isinstance(value, float):
        return f"{value:.3f}"
    return value


def system_metrics(
    logger: logging.Logger, cpu_temperature: float | int | None = None
) -> dict[str, float | int | None]:
    if cpu_temperature is None:
        cpu_temperature = cpu_sensor.read({"enabled": True}, logger).get("cpu_temp")
    if cpu_temperature == config.SENSOR_ERROR_VALUE:
        cpu_temperature = None
    memory_used_pct = None
    try:
        values: dict[str, float] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, raw_value = line.split(":", 1)
            values[key] = float(raw_value.split()[0])
        memory_used_pct = 100.0 * (1.0 - values["MemAvailable"] / values["MemTotal"])
    except (OSError, KeyError, ValueError, IndexError):
        pass
    try:
        cpu_load_1m = float(os.getloadavg()[0])
    except (AttributeError, OSError):
        cpu_load_1m = None
    return {
        "cpu_temperature_c": cpu_temperature,
        "memory_used_pct": memory_used_pct,
        "cpu_load_1m": cpu_load_1m,
    }


def inspect_video(path: Path, wall_duration_s: float) -> dict[str, float | int | None]:
    """Lee metadatos del MP4 sin decodificar todos los fotogramas."""
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        return {"measured_fps": None, "width": None, "height": None}
    try:
        frame_count = float(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        container_fps = float(capture.get(cv2.CAP_PROP_FPS))
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)) or None
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)) or None
        if frame_count > 0 and wall_duration_s > 0:
            measured_fps = frame_count / wall_duration_s
        else:
            measured_fps = container_fps if container_fps > 0 else None
        return {"measured_fps": measured_fps, "width": width, "height": height}
    finally:
        capture.release()
