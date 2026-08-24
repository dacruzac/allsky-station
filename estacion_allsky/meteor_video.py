"""Automatic raw meteor-video acquisition between priority still captures."""

from __future__ import annotations

import csv
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app import config
from app.modules.noches import night_id_for_datetime
from .camera import record_meteor_video, remux_h264_to_mp4
from .meteor_video_common import (
    inspect_video as _inspect_video,
    now as _now,
    system_metrics as _system_metrics,
    to_csv as _to_csv,
    max_exposure_for_fps,
    validate_meteor_video_capture_config,
)
from .utils import seconds_until_next_cycle


CSV_FIELDS = [
    "night_id",
    "segment_start",
    "segment_end",
    "duration_s",
    "video_path",
    "requested_fps",
    "measured_fps",
    "width",
    "height",
    "exposure_us",
    "gain",
    "file_size_bytes",
    "solar_altitude_deg",
    "cloud_coverage_percent",
    "cloud_source",
    "next_scientific_capture_time",
    "video_stop_time",
    "scientific_capture_delay_s",
    "cpu_temperature_c",
    "status",
    "error",
    "video_stop_elapsed_s",
    "remux_elapsed_s",
    "cpu_load_1m",
    "memory_used_pct",
]


@dataclass
class PendingSegment:
    night_root: Path
    segment_start: datetime
    next_capture_time: datetime


class AutomaticMeteorVideoController:
    """Record only in the safe free time after a scientific acquisition."""

    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self.pending_segments: list[PendingSegment] = []
        self.state_path = config.STATE_ROOT / "meteor_video_auto_state.json"
        self.state = self._load_state()
        if config.METEOR_VIDEO_ENABLED:
            validate_meteor_video_capture_config()
            if not 0 <= config.METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT <= 100:
                raise ValueError(
                    "METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT debe estar entre 0 y 100"
                )
            if config.METEOR_VIDEO_CLOUD_COOLDOWN_MIN < 1:
                raise ValueError("METEOR_VIDEO_CLOUD_COOLDOWN_MIN debe ser al menos 1")

    def after_scientific_capture(
        self,
        capture_started_at: datetime,
        night_root: Path,
        solar_altitude_deg: float | None,
        cloud_cover: dict[str, object] | None,
        cpu_temperature_c: float | int | None = None,
    ) -> None:
        """Evaluate cloud cover, then optionally record a bounded segment."""
        self._finalize_pending_segments(capture_started_at)
        if not config.METEOR_VIDEO_ENABLED:
            return
        if (
            solar_altitude_deg is None
            or solar_altitude_deg > config.METEOR_VIDEO_MAX_SOLAR_ALTITUDE_DEG
        ):
            return

        now = _now()
        cloud_percent, cloud_source = self._resolve_cloud_cover(cloud_cover)
        next_capture_time = now + timedelta(seconds=seconds_until_next_cycle(now))
        cooldown_until = self._datetime_from_state("cloud_cooldown_until")
        if cooldown_until is not None and now < cooldown_until:
            self._write_skipped(
                "cloud_cooldown",
                night_root,
                now,
                next_capture_time,
                solar_altitude_deg,
                cloud_percent,
                cloud_source,
                cpu_temperature_c,
            )
            return
        if (
            cloud_percent is not None
            and cloud_percent > config.METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT
        ):
            cooldown_until = now + timedelta(
                minutes=config.METEOR_VIDEO_CLOUD_COOLDOWN_MIN
            )
            self.state["cloud_cooldown_until"] = cooldown_until.isoformat()
            self._save_state()
            self._write_skipped(
                "cloud_coverage_above_threshold",
                night_root,
                now,
                next_capture_time,
                solar_altitude_deg,
                cloud_percent,
                cloud_source,
                cpu_temperature_c,
            )
            self.logger.info(
                "METEOR_VIDEO_AUTO | nubosidad %.1f%% > %.1f%%; pausa hasta %s",
                cloud_percent,
                config.METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT,
                cooldown_until.isoformat(),
            )
            return

        latest_stop_time = next_capture_time - timedelta(
            seconds=(
                config.METEOR_VIDEO_STOP_MARGIN_SEC
                + config.METEOR_VIDEO_FINALIZE_RESERVE_SEC
            )
        )
        available_s = (latest_stop_time - now).total_seconds()
        if available_s < config.METEOR_VIDEO_MIN_SEGMENT_SEC:
            self._write_skipped(
                "insufficient_free_interval",
                night_root,
                now,
                next_capture_time,
                solar_altitude_deg,
                cloud_percent,
                cloud_source,
                cpu_temperature_c,
            )
            return
        self._record_segment(
            night_root,
            now,
            next_capture_time,
            available_s,
            solar_altitude_deg,
            cloud_percent,
            cloud_source,
            cpu_temperature_c,
        )

    def _resolve_cloud_cover(
        self, cloud_cover: dict[str, object] | None
    ) -> tuple[float | None, str]:
        raw_value = (cloud_cover or {}).get("cobertura_nubes_area_cielo_pct")
        try:
            current = float(raw_value) if raw_value is not None else None
        except (TypeError, ValueError):
            current = None
        if current is not None:
            current = max(0.0, min(100.0, current))
            return current, "current_scientific_image"

        return None, "unavailable"

    def _record_segment(
        self,
        night_root: Path,
        started_at: datetime,
        next_capture_time: datetime,
        available_s: float,
        solar_altitude_deg: float,
        cloud_percent: float | None,
        cloud_source: str,
        cpu_temperature_c: float | int | None,
    ) -> None:
        night_id = night_id_for_datetime(started_at)
        output_dir = night_root / config.METEOR_VIDEO_OPERATION_ROOT_NAME
        output_dir.mkdir(parents=True, exist_ok=True)
        video_path = output_dir / f"video_{started_at.strftime('%Y%m%d_%H%M%S')}.mp4"
        raw_video_path = video_path.with_suffix(".h264")
        exposure_us = max_exposure_for_fps(config.METEOR_VIDEO_FPS)
        self.logger.info(
            "METEOR_VIDEO_AUTO | fragmento inicia=%s limite=%s duracion_objetivo=%.3fs "
            "nubosidad=%s fuente=%s",
            started_at.isoformat(),
            next_capture_time.isoformat(),
            available_s,
            "N/D" if cloud_percent is None else f"{cloud_percent:.1f}%",
            cloud_source,
        )
        status, error = "completed", ""
        wall_started = time.monotonic()
        elapsed_s = 0.0
        remux_elapsed_s = 0.0
        stopped_at: datetime | None = None
        capture_error: Exception | None = None
        try:
            elapsed_s = record_meteor_video(
                raw_video_path if config.METEOR_VIDEO_CODEC == "h264" else video_path,
                width=config.METEOR_VIDEO_WIDTH,
                height=config.METEOR_VIDEO_HEIGHT,
                fps=config.METEOR_VIDEO_FPS,
                exposure_us=exposure_us,
                gain=config.METEOR_VIDEO_GAIN,
                duration_s=available_s,
            )
            stopped_at = _now()
            if config.METEOR_VIDEO_CODEC == "h264":
                remaining_before_photo_s = max(
                    0.0,
                    (next_capture_time - _now()).total_seconds()
                    - config.METEOR_VIDEO_STOP_MARGIN_SEC,
                )
                remux_budget_s = min(
                    float(config.METEOR_VIDEO_FINALIZE_RESERVE_SEC),
                    remaining_before_photo_s,
                )
                if remux_budget_s < 0.1:
                    raise RuntimeError(
                        "sin tiempo seguro para remultiplexar antes de la foto"
                    )
                remux_elapsed_s = remux_h264_to_mp4(
                    raw_video_path,
                    video_path,
                    fps=config.METEOR_VIDEO_FPS,
                    timeout_s=remux_budget_s,
                )
                raw_video_path.unlink(missing_ok=True)
        except Exception as exc:
            elapsed_s = elapsed_s or (time.monotonic() - wall_started)
            stopped_at = stopped_at or _now()
            status, error = "video_error", str(exc)
            capture_error = exc
            if (
                config.METEOR_VIDEO_CODEC == "h264"
                and raw_video_path.is_file()
                and raw_video_path.stat().st_size > 0
            ):
                remaining_before_photo_s = max(
                    0.0,
                    (next_capture_time - _now()).total_seconds()
                    - config.METEOR_VIDEO_STOP_MARGIN_SEC,
                )
                remux_budget_s = min(
                    float(config.METEOR_VIDEO_FINALIZE_RESERVE_SEC),
                    remaining_before_photo_s,
                )
                try:
                    if remux_budget_s < 0.1:
                        raise RuntimeError(
                            "sin tiempo seguro para recuperar el H.264 antes de la foto"
                        )
                    remux_elapsed_s = remux_h264_to_mp4(
                        raw_video_path,
                        video_path,
                        fps=config.METEOR_VIDEO_FPS,
                        timeout_s=remux_budget_s,
                    )
                    raw_video_path.unlink(missing_ok=True)
                    status = "completed_recovered"
                    error = f"captura recuperada tras: {capture_error}"
                except Exception as recovery_exc:
                    error = f"captura: {capture_error}; recuperacion: {recovery_exc}"
            if status == "video_error":
                self.logger.exception(
                    "METEOR_VIDEO_AUTO | fallo de vídeo aislado; la siguiente foto "
                    "científica conserva la prioridad"
                )
            else:
                self.logger.warning(
                    "METEOR_VIDEO_AUTO | H.264 recuperado tras fallo de cierre: %s",
                    capture_error,
                )
        stopped_at = stopped_at or _now()
        recorded_path = video_path if video_path.is_file() else raw_video_path
        file_size = recorded_path.stat().st_size if recorded_path.is_file() else None
        inspection = (
            _inspect_video(video_path, elapsed_s)
            if video_path.is_file()
            else {
                "measured_fps": None,
                "width": None,
                "height": None,
            }
        )
        metrics = _system_metrics(self.logger, cpu_temperature_c)
        row: dict[str, object] = {
            "night_id": night_id,
            "_night_root": str(night_root),
            "segment_start": started_at,
            "segment_end": stopped_at,
            "duration_s": elapsed_s,
            "video_path": str(recorded_path.relative_to(config.OBSERVATIONS_ROOT)),
            "requested_fps": config.METEOR_VIDEO_FPS,
            "measured_fps": inspection["measured_fps"],
            "width": inspection["width"] or config.METEOR_VIDEO_WIDTH,
            "height": inspection["height"] or config.METEOR_VIDEO_HEIGHT,
            "exposure_us": exposure_us,
            "gain": config.METEOR_VIDEO_GAIN,
            "file_size_bytes": file_size,
            "solar_altitude_deg": solar_altitude_deg,
            "cloud_coverage_percent": cloud_percent,
            "cloud_source": cloud_source,
            "next_scientific_capture_time": next_capture_time,
            "video_stop_time": stopped_at,
            "scientific_capture_delay_s": None,
            "cpu_temperature_c": metrics["cpu_temperature_c"],
            "status": status,
            "error": error,
            "video_stop_elapsed_s": elapsed_s,
            "remux_elapsed_s": remux_elapsed_s,
            "cpu_load_1m": metrics["cpu_load_1m"],
            "memory_used_pct": metrics["memory_used_pct"],
        }
        self._append_row(night_root, row)
        self.pending_segments.append(
            PendingSegment(night_root, started_at, next_capture_time)
        )
        self.logger.info(
            "METEOR_VIDEO_AUTO | fragmento final=%s estado=%s parada=%.3fs remux=%.3fs",
            stopped_at.isoformat(),
            status,
            elapsed_s,
            remux_elapsed_s,
        )

    def _write_skipped(
        self,
        reason: str,
        night_root: Path,
        now: datetime,
        next_capture_time: datetime,
        solar_altitude_deg: float,
        cloud_percent: float | None,
        cloud_source: str,
        cpu_temperature_c: float | int | None,
    ) -> None:
        night_id = night_id_for_datetime(now)
        metrics = _system_metrics(self.logger, cpu_temperature_c)
        self._append_row(
            night_root,
            {
                "night_id": night_id,
                "segment_start": now,
                "segment_end": now,
                "duration_s": 0.0,
                "video_path": "",
                "requested_fps": config.METEOR_VIDEO_FPS,
                "measured_fps": None,
                "width": config.METEOR_VIDEO_WIDTH,
                "height": config.METEOR_VIDEO_HEIGHT,
                "exposure_us": max_exposure_for_fps(config.METEOR_VIDEO_FPS),
                "gain": config.METEOR_VIDEO_GAIN,
                "file_size_bytes": None,
                "solar_altitude_deg": solar_altitude_deg,
                "cloud_coverage_percent": cloud_percent,
                "cloud_source": cloud_source,
                "next_scientific_capture_time": next_capture_time,
                "video_stop_time": now,
                "scientific_capture_delay_s": None,
                "cpu_temperature_c": metrics["cpu_temperature_c"],
                "status": "skipped",
                "error": reason,
                "video_stop_elapsed_s": 0.0,
                "remux_elapsed_s": 0.0,
                "cpu_load_1m": metrics["cpu_load_1m"],
                "memory_used_pct": metrics["memory_used_pct"],
            },
        )
        self.logger.info("METEOR_VIDEO_AUTO | intervalo omitido: %s", reason)

    def _finalize_pending_segments(self, capture_started_at: datetime) -> None:
        for pending in self.pending_segments:
            delay_s = (capture_started_at - pending.next_capture_time).total_seconds()
            self._update_scientific_delay(pending, delay_s)
            self.logger.info(
                "METEOR_VIDEO_AUTO | captura científica objetivo=%s retraso=%.3fs",
                pending.next_capture_time.isoformat(),
                delay_s,
            )
        self.pending_segments.clear()

    @staticmethod
    def _diagnostic_path(night_root: Path) -> Path:
        return night_root / "datos" / config.METEOR_VIDEO_DIAGNOSTIC_FILENAME

    def _append_row(self, night_root: Path, row: dict[str, object]) -> None:
        csv_path = self._diagnostic_path(night_root)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        exists = csv_path.exists()
        with csv_path.open("a", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=CSV_FIELDS)
            if not exists:
                writer.writeheader()
            writer.writerow({key: _to_csv(row.get(key)) for key in CSV_FIELDS})

    def _update_scientific_delay(self, pending: PendingSegment, delay_s: float) -> None:
        csv_path = self._diagnostic_path(pending.night_root)
        if not csv_path.is_file():
            return
        target = _to_csv(pending.segment_start)
        try:
            with csv_path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            for row in reversed(rows):
                if row.get("segment_start") == target:
                    row["scientific_capture_delay_s"] = _to_csv(delay_s)
                    break
            temporary = csv_path.with_suffix(".tmp")
            with temporary.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
                writer.writeheader()
                writer.writerows(
                    {key: row.get(key, "") for key in CSV_FIELDS} for row in rows
                )
            temporary.replace(csv_path)
        except OSError:
            self.logger.exception(
                "METEOR_VIDEO_AUTO | no se pudo actualizar el retraso cientifico"
            )

    def _load_state(self) -> dict[str, object]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}

    def _save_state(self) -> None:
        config.ensure_runtime_directories()
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state), encoding="utf-8")
        temporary.replace(self.state_path)

    def _datetime_from_state(self, key: str) -> datetime | None:
        raw_value = self.state.get(key)
        if not isinstance(raw_value, str):
            return None
        try:
            return datetime.fromisoformat(raw_value)
        except ValueError:
            return None
