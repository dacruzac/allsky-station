"""One-off solar-eclipse video capture without delaying normal acquisitions."""

from __future__ import annotations

import csv
import logging
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app import config
from .camera import camera_control_lock, remux_h264_to_mp4
from .utils import seconds_until_next_cycle


CSV_FIELDS = [
    "segment_start",
    "segment_end",
    "duration_s",
    "video_path",
    "file_size_bytes",
    "fps",
    "width",
    "height",
    "bitrate_bps",
    "exposure",
    "awb",
    "ev",
    "next_scientific_capture_time",
    "latest_safe_video_stop_time",
    "status",
    "error",
]


def _now() -> datetime:
    return datetime.now(ZoneInfo(config.TIMEZONE))


def _parse_event_time(value: str, setting_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{setting_name} debe ser una fecha ISO 8601") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{setting_name} debe incluir el huso horario")
    return parsed


def validate_solar_eclipse_video_config() -> tuple[datetime, datetime]:
    start = _parse_event_time(
        config.SOLAR_ECLIPSE_VIDEO_START,
        "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_START",
    )
    end = _parse_event_time(
        config.SOLAR_ECLIPSE_VIDEO_END,
        "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_END",
    )
    if end <= start:
        raise ValueError("el final de captura del eclipse debe ser posterior al inicio")
    if config.SOLAR_ECLIPSE_VIDEO_FPS <= 0:
        raise ValueError("SOLAR_ECLIPSE_VIDEO_FPS debe ser mayor que cero")
    if config.SOLAR_ECLIPSE_VIDEO_WIDTH <= 0 or config.SOLAR_ECLIPSE_VIDEO_HEIGHT <= 0:
        raise ValueError("las dimensiones del video del eclipse deben ser positivas")
    if config.SOLAR_ECLIPSE_VIDEO_BITRATE <= 0:
        raise ValueError("SOLAR_ECLIPSE_VIDEO_BITRATE debe ser mayor que cero")
    if config.SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB < 0:
        raise ValueError("SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB no puede ser negativo")
    return start, end


def build_solar_eclipse_video_command(output_path: Path, duration_s: float) -> list[str]:
    """Build an auto-exposed daylight H.264 command for one safe segment."""
    command = [
        config.RPICAM_VID_COMMAND,
        "--nopreview",
        "--output",
        str(output_path),
        "--width",
        str(config.SOLAR_ECLIPSE_VIDEO_WIDTH),
        "--height",
        str(config.SOLAR_ECLIPSE_VIDEO_HEIGHT),
        "--framerate",
        str(config.SOLAR_ECLIPSE_VIDEO_FPS),
        "--awb",
        config.SOLAR_ECLIPSE_VIDEO_AWB,
        "--exposure",
        "normal",
        "--metering",
        "average",
        "--ev",
        str(config.SOLAR_ECLIPSE_VIDEO_EV),
        "--codec",
        "h264",
        "--bitrate",
        str(config.SOLAR_ECLIPSE_VIDEO_BITRATE),
        "--inline",
        "--timeout",
        str(max(1, round(float(duration_s) * 1000))),
    ]
    if config.SOLAR_ECLIPSE_VIDEO_SENSOR_MODE:
        command.extend(["--mode", config.SOLAR_ECLIPSE_VIDEO_SENSOR_MODE])
    return command


def record_solar_eclipse_segment(output_path: Path, duration_s: float) -> float:
    """Record one bounded segment under the observatory-wide camera lock."""
    command = build_solar_eclipse_video_command(output_path, duration_s)
    started = time.monotonic()
    with camera_control_lock():
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=max(
                float(duration_s)
                + float(config.METEOR_VIDEO_PROCESS_TIMEOUT_GRACE_SEC),
                3.0,
            ),
        )
    elapsed = time.monotonic() - started
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            f"rpicam-vid del eclipse termino con codigo {result.returncode}: {detail}"
        )
    return elapsed


class SolarEclipseVideoController:
    """Use only free camera time inside the configured one-off event window."""

    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self.event_start: datetime | None = None
        self.event_end: datetime | None = None
        if config.SOLAR_ECLIPSE_VIDEO_ENABLED:
            try:
                self.event_start, self.event_end = validate_solar_eclipse_video_config()
            except (TypeError, ValueError):
                self.logger.exception(
                    "ECLIPSE_VIDEO | configuracion invalida; evento desactivado "
                    "sin afectar a la adquisicion"
                )
            else:
                self.logger.info(
                    "ECLIPSE_VIDEO | programado de %s a %s; maximo=%s",
                    self.event_start.isoformat(),
                    self.event_end.isoformat(),
                    config.SOLAR_ECLIPSE_MAXIMUM,
                )

    @property
    def event_root(self) -> Path:
        return (
            config.OBSERVATIONS_ROOT
            / "eventos"
            / config.SOLAR_ECLIPSE_VIDEO_ROOT_NAME
        )

    def after_scientific_capture(self) -> bool:
        """Record if inside the event; return whether eclipse mode owns this gap."""
        if not config.SOLAR_ECLIPSE_VIDEO_ENABLED:
            return False
        if self.event_start is None or self.event_end is None:
            return False
        now = _now()
        if now < self.event_start or now >= self.event_end:
            return False

        next_capture = now + timedelta(seconds=seconds_until_next_cycle(now))
        latest_safe_stop = next_capture - timedelta(
            seconds=(
                config.METEOR_VIDEO_STOP_MARGIN_SEC
                + config.METEOR_VIDEO_FINALIZE_RESERVE_SEC
            )
        )
        config.OBSERVATIONS_ROOT.mkdir(parents=True, exist_ok=True)
        free_bytes = shutil.disk_usage(config.OBSERVATIONS_ROOT).free
        minimum_free_bytes = config.SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB * (1024**3)
        if free_bytes < minimum_free_bytes:
            self._append_diagnostic(
                now,
                now,
                0.0,
                "",
                0,
                next_capture,
                latest_safe_stop,
                "skipped",
                "insufficient_free_storage",
            )
            self.logger.error(
                "ECLIPSE_VIDEO | espacio libre %.2f GiB inferior a la reserva %.2f GiB",
                free_bytes / (1024**3),
                config.SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB,
            )
            return True

        stop_at = min(latest_safe_stop, self.event_end)
        available_s = (stop_at - now).total_seconds()
        if available_s < config.METEOR_VIDEO_MIN_SEGMENT_SEC:
            self._append_diagnostic(
                now,
                now,
                0.0,
                "",
                0,
                next_capture,
                latest_safe_stop,
                "skipped",
                "insufficient_free_interval",
            )
            return True

        self._record(now, next_capture, latest_safe_stop, available_s)
        return True

    def _record(
        self,
        started_at: datetime,
        next_capture: datetime,
        latest_safe_stop: datetime,
        duration_s: float,
    ) -> None:
        segments = self.event_root / "segmentos"
        segments.mkdir(parents=True, exist_ok=True)
        base = segments / f"eclipse_{started_at.strftime('%Y%m%d_%H%M%S')}"
        raw_path = base.with_suffix(".h264")
        video_path = base.with_suffix(".mp4")
        elapsed = 0.0
        remux_elapsed = 0.0
        stopped_at = started_at
        status = "completed"
        error = ""
        wall_started = time.monotonic()
        try:
            elapsed = record_solar_eclipse_segment(raw_path, duration_s)
            stopped_at = _now()
            remaining = max(
                0.0,
                (next_capture - stopped_at).total_seconds()
                - config.METEOR_VIDEO_STOP_MARGIN_SEC,
            )
            budget = min(float(config.METEOR_VIDEO_FINALIZE_RESERVE_SEC), remaining)
            if budget < 0.1:
                raise RuntimeError("sin tiempo seguro para encapsular antes de la foto")
            remux_elapsed = remux_h264_to_mp4(
                raw_path,
                video_path,
                fps=config.SOLAR_ECLIPSE_VIDEO_FPS,
                timeout_s=budget,
            )
            raw_path.unlink(missing_ok=True)
        except Exception as exc:
            elapsed = elapsed or (time.monotonic() - wall_started)
            stopped_at = _now()
            status = "video_error"
            error = str(exc)
            if raw_path.is_file() and raw_path.stat().st_size > 0:
                remaining = max(
                    0.0,
                    (next_capture - stopped_at).total_seconds()
                    - config.METEOR_VIDEO_STOP_MARGIN_SEC,
                )
                budget = min(float(config.METEOR_VIDEO_FINALIZE_RESERVE_SEC), remaining)
                try:
                    if budget < 0.1:
                        raise RuntimeError("sin tiempo seguro para recuperar el H.264")
                    remux_elapsed = remux_h264_to_mp4(
                        raw_path,
                        video_path,
                        fps=config.SOLAR_ECLIPSE_VIDEO_FPS,
                        timeout_s=budget,
                    )
                    raw_path.unlink(missing_ok=True)
                    status = "completed_recovered"
                except Exception as recovery_exc:
                    error = f"captura: {exc}; recuperacion: {recovery_exc}"
            if status == "video_error":
                self.logger.exception(
                    "ECLIPSE_VIDEO | fallo aislado; la siguiente foto conserva prioridad"
                )

        recorded = video_path if video_path.is_file() else raw_path
        size = recorded.stat().st_size if recorded.is_file() else 0
        self._append_diagnostic(
            started_at,
            stopped_at,
            elapsed,
            str(recorded),
            size,
            next_capture,
            latest_safe_stop,
            status,
            error,
        )
        self.logger.info(
            "ECLIPSE_VIDEO | %s duracion=%.3fs remux=%.3fs siguiente_foto=%s",
            status,
            elapsed,
            remux_elapsed,
            next_capture.isoformat(),
        )

    def _append_diagnostic(
        self,
        start: datetime,
        end: datetime,
        duration_s: float,
        video_path: str,
        file_size: int,
        next_capture: datetime,
        latest_safe_stop: datetime,
        status: str,
        error: str,
    ) -> None:
        self.event_root.mkdir(parents=True, exist_ok=True)
        path = self.event_root / config.SOLAR_ECLIPSE_VIDEO_DIAGNOSTIC_FILENAME
        exists = path.is_file()
        with path.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            if not exists:
                writer.writeheader()
            writer.writerow(
                {
                    "segment_start": start.isoformat(),
                    "segment_end": end.isoformat(),
                    "duration_s": f"{duration_s:.3f}",
                    "video_path": video_path,
                    "file_size_bytes": file_size,
                    "fps": config.SOLAR_ECLIPSE_VIDEO_FPS,
                    "width": config.SOLAR_ECLIPSE_VIDEO_WIDTH,
                    "height": config.SOLAR_ECLIPSE_VIDEO_HEIGHT,
                    "bitrate_bps": config.SOLAR_ECLIPSE_VIDEO_BITRATE,
                    "exposure": "auto",
                    "awb": config.SOLAR_ECLIPSE_VIDEO_AWB,
                    "ev": config.SOLAR_ECLIPSE_VIDEO_EV,
                    "next_scientific_capture_time": next_capture.isoformat(),
                    "latest_safe_video_stop_time": latest_safe_stop.isoformat(),
                    "status": status,
                    "error": error,
                }
            )
