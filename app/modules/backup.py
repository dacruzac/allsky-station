"""Copias verificables a Google Drive mediante ``rclone copy``.

Este módulo no contiene credenciales y nunca usa ``rclone sync`` para datos
científicos, por lo que una limpieza local no puede borrar el remoto.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from app import config
from app.modules.logging_utils import exclusive_lock, get_logger
from app.modules.noches import (
    last_closed_night,
    list_nights,
    paths_for_night,
    write_marker,
)


def _run(
    command: list[str],
    logger,
    timeout_seconds: int | None = None,
    retries: int | None = None,
) -> subprocess.CompletedProcess[str] | None:
    """Run rclone with bounded retries while leaving its progress visible."""
    timeout = (
        config.GDRIVE_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    )
    retry_count = config.GDRIVE_RETRIES if retries is None else retries
    for attempt in range(1, retry_count + 2):
        action = command[1] if len(command) > 1 else "comando"
        logger.info(
            "rclone %s iniciado (intento %s/%s)",
            action,
            attempt,
            retry_count + 1,
        )
        try:
            result = subprocess.run(
                command,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.error("rclone no se pudo ejecutar (intento %s): %s", attempt, exc)
            result = None
        if result is not None and result.returncode == 0:
            logger.info("rclone %s terminado correctamente", action)
            return result
        if result is not None:
            logger.error(
                "rclone %s falló (intento %s) con código %s; "
                "el detalle aparece en las líneas anteriores",
                action,
                attempt,
                result.returncode,
            )
        if attempt <= retry_count:
            time.sleep(attempt * 3)
    return None


def _rclone_common_arguments() -> list[str]:
    """Conservative Drive settings that avoid a burst of API queries."""
    return [
        "--fast-list",
        "--transfers",
        str(max(1, config.GDRIVE_TRANSFERS)),
        "--checkers",
        str(max(1, config.GDRIVE_CHECKERS)),
        "--tpslimit",
        str(max(0.1, config.GDRIVE_TPS_LIMIT)),
        "--contimeout",
        f"{max(1, config.GDRIVE_CONNECT_TIMEOUT_SECONDS)}s",
        "--timeout",
        f"{max(1, config.GDRIVE_IO_TIMEOUT_SECONDS)}s",
        "--stats",
        "1m",
        "--stats-one-line",
        "--stats-log-level",
        "NOTICE",
        "--log-level",
        "NOTICE",
    ]


def _mkdir_command(destination: str) -> list[str]:
    """Build a short preflight that validates Drive and exposes the target."""
    return [
        config.RCLONE_COMMAND,
        "mkdir",
        "--contimeout",
        f"{max(1, config.GDRIVE_CONNECT_TIMEOUT_SECONDS)}s",
        "--timeout",
        f"{max(1, config.GDRIVE_IO_TIMEOUT_SECONDS)}s",
        destination,
    ]


def _prepare_remote_directory(destination: str, logger) -> bool:
    """Create/check the remote directory before an otherwise long local scan."""
    timeout = max(1, config.GDRIVE_PREFLIGHT_TIMEOUT_SECONDS)
    if (
        _run(_mkdir_command(destination), logger, timeout_seconds=timeout, retries=0)
        is None
    ):
        logger.error(
            "Drive no está accesible o no permite crear el destino: %s", destination
        )
        return False
    logger.info("Destino Drive preparado: %s", destination)
    return True


def _copy_command(
    source: Path, destination: str, exclude_patterns: tuple[str, ...] = ()
) -> list[str]:
    command = [config.RCLONE_COMMAND, "copy", *_rclone_common_arguments()]
    for pattern in exclude_patterns:
        command.extend(["--exclude", pattern])
    command.extend([str(source), destination])
    return command


def _check_command(
    source: Path,
    destination: str,
    include_patterns: tuple[str, ...] = (),
    exclude_patterns: tuple[str, ...] = (),
) -> list[str]:
    command = [config.RCLONE_COMMAND, "check", *_rclone_common_arguments(), "--one-way"]
    for pattern in include_patterns:
        command.extend(["--include", pattern])
    for pattern in exclude_patterns:
        command.extend(["--exclude", pattern])
    command.extend([str(source), destination])
    return command


def _meteor_detection_markers(paths) -> tuple[Path, ...]:
    output_dir = paths.meteor_candidates
    markers: list[Path] = []
    if config.METEOR_DETECTION_ENABLED:
        markers.append(output_dir / "deteccion_meteoros.ok")
    if config.METEOR_VIDEO_DETECTION_ENABLED:
        markers.append(output_dir / "videos" / "deteccion_videos_meteoros.ok")
    return tuple(markers)


def _night_backup_filters(
    paths, extra_patterns: tuple[str, ...] = ()
) -> tuple[tuple[str, ...], tuple[Path, ...]]:
    """Always omit raw video and gate candidate products until detection commits."""
    raw_video_names = (
        config.METEOR_VIDEO_OPERATION_ROOT_NAME,
        *config.METEOR_VIDEO_LEGACY_ROOT_NAMES,
    )
    patterns = [
        *extra_patterns,
        *(f"/{name}/**" for name in raw_video_names),
        # The former product location must never be uploaded after migration.
        f"productos/{config.METEOR_DETECTION_FOLDER_NAME}/**",
        "**/*.tmp.mp4",
        "**/*.partial.mp4",
        "**/*.processing.mp4",
        "**/*.tmp",
        "**/.videos.staging/**",
        "**/.videos.backup/**",
    ]
    required_markers = _meteor_detection_markers(paths)
    missing_markers = tuple(
        marker for marker in required_markers if not marker.is_file()
    )
    if missing_markers:
        patterns.append(f"/{config.METEOR_DETECTION_FOLDER_NAME}/**")
    return tuple(dict.fromkeys(patterns)), missing_markers


def remote_night_path(night_id: str) -> str:
    return f"{config.DRIVE_REMOTE}/observaciones/{night_id[:7]}/{night_id}"


def monthly_brightness_path(night_id: str) -> Path:
    paths = paths_for_night(night_id)
    return paths.root.parent / f"brillo_nocturno_{paths.root.parent.name}.csv"


def monthly_station_summary_path(night_id: str) -> Path:
    paths = paths_for_night(night_id)
    return paths.root.parent / f"resumen_mes_{paths.root.parent.name}.csv"


def monthly_summary_marker(path: Path) -> Path:
    """Marcador estable por tipo de resumen, independiente del mes."""
    prefix, _month_id = path.stem.rsplit("_", 1)
    return path.parent / f".{prefix}_gdrive_verificado.ok"


def remote_month_path(month_id: str) -> str:
    return f"{config.DRIVE_REMOTE}/observaciones/{month_id}"


def _backup_monthly_summary_file(path: Path, logger) -> bool:
    """Copiar y verificar un resumen mensual antes de permitir su retención."""
    if not path.is_file():
        return True
    destination = remote_month_path(path.parent.name)
    remote_file = f"{destination}/{path.name}"
    if _run(_copy_command(path, destination), logger) is None:
        return False
    if _run(_check_command(path.parent, destination, (path.name,)), logger) is None:
        return False
    write_marker(
        monthly_summary_marker(path), "backup_gdrive.py", "verified", remote_file
    )
    logger.info("Resumen mensual verificado: %s", path)
    return True


def backup_monthly_brightness() -> int:
    """Respaldar todos los resúmenes mensuales de brillo existentes."""
    logger = get_logger("backup_gdrive", "backup_gdrive.log")
    if not config.ENABLE_GDRIVE_BACKUP:
        logger.info("Google Drive desactivado por configuración")
        return 0
    root = config.OBSERVATIONS_ROOT
    summaries = sorted(
        path
        for pattern in ("brillo_nocturno_*.csv", "resumen_mes_*.csv")
        for path in root.glob(f"[0-9][0-9][0-9][0-9]-[0-9][0-9]/{pattern}")
    )
    with exclusive_lock(
        "gdrive_backup.lock", logger, config.SYNC_LOCK_STALE_HOURS
    ) as acquired:
        if not acquired:
            return 0
        failed = 0
        for path in summaries:
            failed += int(not _backup_monthly_summary_file(path, logger))
        logger.info(
            "Resúmenes mensuales procesados: %s; fallidos: %s", len(summaries), failed
        )
        return 1 if failed else 0


def backup_night(
    night_id: str,
    verify: bool = False,
    timeout_seconds: int | None = None,
    retries: int | None = None,
    exclude_patterns: tuple[str, ...] = (),
) -> int:
    logger = get_logger("backup_gdrive", "backup_gdrive.log")
    if not config.ENABLE_GDRIVE_BACKUP:
        logger.info("Google Drive desactivado por configuración")
        return 0
    paths = paths_for_night(night_id)
    if not paths.root.is_dir():
        logger.error("Noche inexistente para backup: %s", paths.root)
        return 2
    effective_excludes, missing_meteor_markers = _night_backup_filters(
        paths, exclude_patterns
    )
    with exclusive_lock(
        "gdrive_backup.lock", logger, config.SYNC_LOCK_STALE_HOURS
    ) as acquired:
        if not acquired:
            return 0
        destination = remote_night_path(night_id)
        logger.info(
            "Inicio de copia de noche: %s -> %s; exclusiones=%s",
            paths.root,
            destination,
            ", ".join(effective_excludes) if effective_excludes else "ninguna",
        )
        if not _prepare_remote_directory(destination, logger):
            return 1
        if missing_meteor_markers:
            logger.info(
                "Candidatos de meteoros aplazados para %s; faltan marcadores: %s",
                night_id,
                ", ".join(str(path) for path in missing_meteor_markers),
            )
        if (
            _run(
                _copy_command(paths.root, destination, effective_excludes),
                logger,
                timeout_seconds,
                retries,
            )
            is None
        ):
            return 1
        if not verify:
            return 0
        if missing_meteor_markers:
            logger.warning(
                "Verificacion de %s aplazada hasta que termine el detector de meteoros",
                night_id,
            )
            return 1
        check = _check_command(
            paths.root, destination, exclude_patterns=effective_excludes
        )
        if _run(check, logger, timeout_seconds, retries) is None:
            return 1
        write_marker(paths.gdrive_marker, "backup_gdrive.py", "verified", destination)
        logger.info("Backup verificado: %s", destination)
        _backup_monthly_summary_file(monthly_brightness_path(night_id), logger)
        _backup_monthly_summary_file(monthly_station_summary_path(night_id), logger)
        return 0


def pending_night_backups() -> list[str]:
    """Return closed nights not yet verified in Drive, oldest first."""
    closed_through = last_closed_night()
    if not closed_through:
        return []
    return [
        night_id
        for night_id in list_nights()
        if night_id <= closed_through
        and paths_for_night(night_id).root.is_dir()
        and not paths_for_night(night_id).gdrive_marker.is_file()
    ]


def recover_pending_nights(max_nights: int | None = None) -> int:
    """Back up closed nights that have not yet been verified in Drive.

    A nightly marker is written only after ``rclone check`` succeeds. That
    makes it a persistent queue: an interrupted upload remains pending and is
    retried later, while an already completed night is ignored.
    """
    logger = get_logger("backup_gdrive", "backup_gdrive.log")
    if not config.ENABLE_GDRIVE_BACKUP:
        logger.info("Google Drive desactivado por configuración")
        return 0
    limit = (
        config.GDRIVE_RECOVERY_MAX_NIGHTS_PER_RUN if max_nights is None else max_nights
    )
    if limit < 1:
        logger.info(
            "Recuperación de copias pendientes desactivada por límite: %s", limit
        )
        return 0
    pending = pending_night_backups()
    if not pending:
        logger.info("No hay noches cerradas para recuperar")
        return 0
    selected = pending[:limit]
    logger.info(
        "Intento de recuperación Drive: pendientes=%s; siguiente=%s",
        len(pending),
        ", ".join(selected) if selected else "ninguna",
    )
    for night_id in selected:
        if (
            backup_night(
                night_id,
                verify=True,
                timeout_seconds=config.GDRIVE_RECOVERY_TIMEOUT_SECONDS,
                retries=config.GDRIVE_RECOVERY_RETRIES,
            )
            != 0
        ):
            logger.warning("Recuperación aplazada tras fallo: %s", night_id)
            return 1
    return 0


def _backup_tree(
    source: Path, destination: str, label: str, verify: bool = False
) -> int:
    logger = get_logger("backup_gdrive", "backup_gdrive.log")
    if not config.ENABLE_GDRIVE_BACKUP:
        logger.info("Google Drive desactivado por configuración")
        return 0
    if not source.is_dir():
        logger.info("No existe %s; no se copia", source)
        return 0
    with exclusive_lock(
        "gdrive_backup.lock", logger, config.SYNC_LOCK_STALE_HOURS
    ) as acquired:
        if not acquired:
            return 0
        if _run(_copy_command(source, destination), logger) is None:
            return 1
        if verify and _run(_check_command(source, destination), logger) is None:
            return 1
        logger.info(
            "Backup de %s terminado%s", label, " y verificado" if verify else ""
        )
        return 0


def backup_calibration(verify: bool = False) -> int:
    return _backup_tree(
        config.CALIBRATION_ROOT,
        f"{config.DRIVE_REMOTE}/calibracion",
        "calibración",
        verify,
    )


def backup_code(verify: bool = False) -> int:
    logger = get_logger("backup_gdrive", "backup_gdrive.log")
    if not config.ENABLE_GDRIVE_BACKUP:
        logger.info("Google Drive desactivado por configuración")
        return 0
    with exclusive_lock(
        "gdrive_backup.lock", logger, config.SYNC_LOCK_STALE_HOURS
    ) as acquired:
        if not acquired:
            return 0
        command = _copy_command(
            config.PROJECT_ROOT, f"{config.DRIVE_REMOTE}/backups_codigo"
        )
        for pattern in (
            "observaciones/**",
            "runtime/**",
            "secrets/**",
            "**/.env",
            "**/rclone.conf",
            "**/__pycache__/**",
            "**/*.pyc",
            ".git/**",
        ):
            command.extend(["--exclude", pattern])
        if _run(command, logger) is None:
            return 1
        destination = f"{config.DRIVE_REMOTE}/backups_codigo"
        if verify:
            check = _check_command(config.PROJECT_ROOT, destination)
            for pattern in (
                "observaciones/**",
                "runtime/**",
                "secrets/**",
                "**/.env",
                "**/rclone.conf",
                "**/__pycache__/**",
                "**/*.pyc",
                ".git/**",
            ):
                check.extend(["--exclude", pattern])
            if _run(check, logger) is None:
                return 1
        return 0
