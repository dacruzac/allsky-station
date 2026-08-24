#!/usr/bin/env python3
"""Exportador opcional, de solo lectura, de CSV all-sky a Grafana Cloud.

No importa modulos del observatorio ni modifica sus datos. Lee lineas CSV ya
completas, conserva un cursor local y envia campos numericos mediante Influx
Line Protocol al endpoint de metricas de Grafana Cloud.
"""

from __future__ import annotations

import argparse
import base64
import csv
import io
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Iterable
from zoneinfo import ZoneInfo


MODULE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = MODULE_ROOT / "config" / "grafana_cloud.env"
DEFAULT_STATE_PATH = MODULE_ROOT / "state" / "cursor.json"
DEFAULT_LOG_PATH = MODULE_ROOT / "logs" / "grafana_cloud.log"
TIMEZONE = ZoneInfo("UTC")
MEASUREMENT = "allsky_observation"
BRIGHTNESS_MEASUREMENT = "allsky_brightness_hourly"
TEST_MEASUREMENT = "allsky_connection_test"
INFLUX_WRITE_PATH = "/api/v1/push/influx/write"
CONFIG_KEY = re.compile(r"^[A-Z][A-Z0-9_]*$")
SAFE_STATION = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


# Los nombres de los campos proceden de las columnas realmente presentes en
# app/config.py. Las nuevas columnas numericas se exportan con csv_ como prefijo.
KNOWN_NUMERIC_FIELDS = {
    "tiempo_captura": "capture_duration_seconds",
    "brillo_medio": "mean_brightness_instrumental",
    "lux": "illuminance_lux",
    "light_ch0": "light_channel_0",
    "light_ch1": "light_channel_1",
    "light_integration_ms": "light_integration_milliseconds",
    "temperatura_ext": "temperature_external_celsius",
    "humedad_ext": "humidity_external_percent",
    "presion_ext": "pressure_external_hpa",
    "pressure_sea_level_hpa": "pressure_sea_level_hpa",
    "temperatura_int": "temperature_internal_celsius",
    "humedad_int": "humidity_internal_percent",
    "presion_int": "pressure_internal_hpa",
    "cpu_temp": "cpu_temperature_celsius",
    "wind_speed_kt": "wind_speed_knots",
    "wind_gust_kt": "wind_gust_knots",
    "wind_sample_seconds": "wind_sample_seconds",
    "wind_pulse_count": "wind_pulse_count",
    "wind_direction_deg": "wind_direction_degrees",
    "cobertura_nubes_pixeles_pct": "cloud_coverage_pixels_percent",
    "cobertura_nubes_area_cielo_pct": "cloud_coverage_sky_area_percent",
}
NON_NUMERIC_COLUMNS = {
    "timestamp",
    "mode",
    "imagen",
    "gain",
    "shutter_s",
    "light_gain",
    "light_status",
    "wind_direction_cardinal",
}
SENSOR_ERROR_VALUES = {-999.0}
MODE_CODES = {"DIA": 0.0, "CREPUSCULO": 1.0, "NOCHE": 2.0}


class ConfigurationError(ValueError):
    """Configuration error whose text never includes secret values."""


class SendError(RuntimeError):
    """Failure communicating with Grafana Cloud without leaking credentials."""


@dataclass(frozen=True)
class Config:
    enabled: bool
    project_root: Path
    observations_root: Path
    station_id: str
    metrics_url: str
    metrics_user_id: str
    access_policy_token: str
    send_interval_seconds: int
    http_timeout_seconds: int
    batch_max_rows: int
    initial_backfill_minutes: int
    cursor_missing_file_retention_days: int
    log_max_bytes: int
    log_backup_count: int
    state_path: Path
    log_path: Path

@dataclass
class CycleResult:
    files_seen: int = 0
    rows_sent: int = 0
    rows_skipped: int = 0
    rows_waiting: int = 0


def _parse_bool(value: str, key: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "si", "sí"}:
        return True
    if normalized in {"0", "false", "no"}:
        return False
    raise ConfigurationError(f"{key} debe ser true o false")


def _parse_int(value: str, key: str, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ConfigurationError(f"{key} debe ser un entero") from exc
    if not minimum <= parsed <= maximum:
        raise ConfigurationError(f"{key} debe estar entre {minimum} y {maximum}")
    return parsed


def load_env_file(path: Path) -> dict[str, str]:
    """Read a simple KEY=value file without executing it as shell code."""
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError as exc:
        raise ConfigurationError(
            f"No existe configuracion local: {path}. Ejecute 'grafana-cloudctl install' o 'configure'."
        ) from exc
    except OSError as exc:
        raise ConfigurationError(f"No se pudo leer la configuracion local: {exc}") from exc

    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigurationError(f"Linea {line_number} invalida en configuracion; use KEY=valor")
        key, value = line.split("=", 1)
        key = key.strip()
        if not CONFIG_KEY.fullmatch(key):
            raise ConfigurationError(f"Nombre de clave invalido en linea {line_number}")
        values[key] = value.strip()
    return values


def _setting(values: dict[str, str], key: str, default: str = "") -> str:
    return os.environ.get(key, values.get(key, default)).strip()


def load_config(config_path: Path | None = None) -> Config:
    global TIMEZONE
    config_path = config_path or Path(os.environ.get("GRAFANA_CONFIG_FILE", DEFAULT_CONFIG_PATH))
    values = load_env_file(config_path)
    timezone_name = _setting(values, "OBSERVATORY_TIMEZONE", "UTC")
    try:
        TIMEZONE = ZoneInfo(timezone_name)
    except Exception as exc:
        raise ConfigurationError("OBSERVATORY_TIMEZONE debe ser una zona IANA válida") from exc
    module_root = config_path.resolve().parents[1]
    project_root = Path(_setting(values, "OBSERVATORY_PROJECT_ROOT", str(DEFAULT_PROJECT_ROOT))).expanduser()
    observations_root = Path(
        _setting(
            values,
            "OBSERVATORY_OBSERVATIONS_ROOT",
            str(project_root.parent / "observaciones"),
        )
    ).expanduser()
    state_path = Path(os.environ.get("GRAFANA_STATE_FILE", module_root / "state" / "cursor.json"))
    log_path = Path(os.environ.get("GRAFANA_LOG_FILE", module_root / "logs" / "grafana_cloud.log"))
    return Config(
        enabled=_parse_bool(_setting(values, "GRAFANA_ENABLED", "false"), "GRAFANA_ENABLED"),
        project_root=project_root,
        observations_root=observations_root,
        station_id=_setting(values, "STATION_ID", "allsky_station"),
        metrics_url=_setting(values, "GRAFANA_METRICS_URL"),
        metrics_user_id=_setting(values, "GRAFANA_METRICS_USER_ID"),
        access_policy_token=_setting(values, "GRAFANA_CLOUD_ACCESS_POLICY_TOKEN"),
        send_interval_seconds=_parse_int(_setting(values, "SEND_INTERVAL_SECONDS", "60"), "SEND_INTERVAL_SECONDS", 15, 86400),
        http_timeout_seconds=_parse_int(_setting(values, "HTTP_TIMEOUT_SECONDS", "10"), "HTTP_TIMEOUT_SECONDS", 1, 120),
        batch_max_rows=_parse_int(_setting(values, "BATCH_MAX_ROWS", "60"), "BATCH_MAX_ROWS", 1, 1000),
        initial_backfill_minutes=_parse_int(_setting(values, "INITIAL_BACKFILL_MINUTES", "60"), "INITIAL_BACKFILL_MINUTES", 0, 1440),
        cursor_missing_file_retention_days=_parse_int(
            _setting(values, "CURSOR_MISSING_FILE_RETENTION_DAYS", "30"),
            "CURSOR_MISSING_FILE_RETENTION_DAYS", 10, 3650,
        ),
        log_max_bytes=_parse_int(_setting(values, "LOG_MAX_BYTES", "1048576"), "LOG_MAX_BYTES", 65536, 10485760),
        log_backup_count=_parse_int(_setting(values, "LOG_BACKUP_COUNT", "5"), "LOG_BACKUP_COUNT", 1, 20),
        state_path=state_path,
        log_path=log_path,
    )


def endpoint_host(url: str) -> str:
    """Return only the endpoint host for safe operational messages."""
    try:
        return urllib.parse.urlsplit(url).hostname or "destino no valido"
    except ValueError:
        return "destino no valido"


def validate_config(config: Config, require_credentials: bool = True, require_source: bool = False) -> list[str]:
    """Validate configuration without displaying any credential or token."""
    issues: list[str] = []
    if not SAFE_STATION.fullmatch(config.station_id):
        issues.append("STATION_ID solo admite letras, numeros, punto, guion y guion bajo (maximo 80 caracteres)")

    try:
        url = urllib.parse.urlsplit(config.metrics_url)
    except ValueError:
        url = urllib.parse.SplitResult("", "", "", "", "")
    if url.scheme != "https" or not url.hostname:
        issues.append("GRAFANA_METRICS_URL debe ser una URL HTTPS valida")
    elif url.username or url.password or url.query or url.fragment:
        issues.append("GRAFANA_METRICS_URL no debe incluir credenciales, parametros ni fragmentos")
    elif url.path.rstrip("/") != INFLUX_WRITE_PATH:
        issues.append(f"GRAFANA_METRICS_URL debe terminar en {INFLUX_WRITE_PATH}")

    if require_credentials:
        if not config.metrics_user_id:
            issues.append("Falta GRAFANA_METRICS_USER_ID")
        if not config.access_policy_token:
            issues.append("Falta GRAFANA_CLOUD_ACCESS_POLICY_TOKEN")
    if require_source and not config.observations_root.is_dir():
        issues.append(f"No existe la carpeta de observaciones: {config.observations_root}")
    return issues


def setup_logger(config: Config, console: bool = True) -> logging.Logger:
    config.log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("grafana_cloud")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    target = config.log_path.resolve()
    for handler in list(logger.handlers):
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename).resolve() == target:
            continue
        logger.removeHandler(handler)
        handler.close()
    if not any(isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename).resolve() == target for handler in logger.handlers):
        handler = RotatingFileHandler(
            target,
            maxBytes=config.log_max_bytes,
            backupCount=config.log_backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(handler)
    if console and not any(getattr(handler, "_grafana_console", False) for handler in logger.handlers):
        console_handler = logging.StreamHandler()
        console_handler._grafana_console = True  # type: ignore[attr-defined]
        console_handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
        logger.addHandler(console_handler)
    return logger


class CursorStore:
    """Small JSON cursor. It belongs only to grafana_cloud/state/."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, object] = {"version": 1, "files": {}}

    @property
    def files(self) -> dict[str, dict[str, object]]:
        raw = self.data.setdefault("files", {})
        if not isinstance(raw, dict):
            self.data["files"] = {}
            raw = self.data["files"]
        return raw  # type: ignore[return-value]

    @property
    def brightness_rows(self) -> dict[str, str]:
        """Remember exported hourly windows independently of byte offsets."""
        raw = self.data.setdefault("brightness_rows", {})
        if not isinstance(raw, dict):
            self.data["brightness_rows"] = {}
            raw = self.data["brightness_rows"]
        return raw  # type: ignore[return-value]

    def load(self, logger: logging.Logger) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("files", {}), dict):
                raise ValueError("estructura invalida")
            self.data = raw
        except FileNotFoundError:
            return
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("Estado local no interpretable; se reiniciara de forma conservadora: %s", exc)
            self.data = {"version": 1, "files": {}}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".cursor-", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, ensure_ascii=False, sort_keys=True, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    @staticmethod
    def _night_date_from_key(key: str) -> datetime | None:
        match = re.search(r"(?:^|[\\/])(\d{4}-\d{2}-\d{2})(?:[\\/]|\|)", key)
        if not match:
            return None
        try:
            return datetime.strptime(match.group(1), "%Y-%m-%d")
        except ValueError:
            return None

    def prune_missing_files(self, now: datetime, retention_days: int, logger: logging.Logger) -> None:
        """Olvidar cursores de CSV borrados hace tiempo, sin reenviar datos actuales."""
        cutoff = now.replace(tzinfo=None) - timedelta(days=retention_days)

        def expired_missing(key: str) -> bool:
            path_key = key.rsplit("|", 1)[0]
            captured_date = self._night_date_from_key(path_key)
            return captured_date is not None and captured_date < cutoff and not Path(path_key).is_file()

        files_removed = sum(1 for key in list(self.files) if expired_missing(key))
        brightness_removed = sum(1 for key in list(self.brightness_rows) if expired_missing(key))
        if not files_removed and not brightness_removed:
            return
        for key in list(self.files):
            if expired_missing(key):
                self.files.pop(key, None)
        for key in list(self.brightness_rows):
            if expired_missing(key):
                self.brightness_rows.pop(key, None)
        self.save()
        logger.info(
            "Cursor Grafana depurado: CSV=%s, ventanas de brillo=%s", files_removed, brightness_removed
        )


def file_identity(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"device": int(stat.st_dev), "inode": int(stat.st_ino)}


def discover_csvs(observations_root: Path) -> list[Path]:
    """Discover only actual observation CSVs, never reports or debug products."""
    if not observations_root.is_dir():
        return []
    candidates = observations_root.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]/datos/datos_*.csv")
    return sorted(path for path in candidates if path.is_file())


def discover_brightness_csvs(observations_root: Path) -> list[Path]:
    """Discover the independent hourly brightness CSVs, never acquisition CSVs."""
    if not observations_root.is_dir():
        return []
    pattern = (
        "[0-9][0-9][0-9][0-9]-[0-9][0-9]/"
        "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]/"
        "productos/brillo_nocturno/brillo_horario_*.csv"
    )
    return sorted(path for path in observations_root.glob(pattern) if path.is_file())


def parse_csv_line(raw_line: bytes) -> list[str] | None:
    try:
        decoded = raw_line.decode("utf-8-sig")
        row = next(csv.reader(io.StringIO(decoded), strict=True), None)
    except (UnicodeDecodeError, csv.Error):
        return None
    return row


def read_header(path: Path) -> list[str] | None:
    try:
        with path.open("rb") as handle:
            first_line = handle.readline()
    except OSError:
        return None
    header = parse_csv_line(first_line)
    if not header or "timestamp" not in header:
        return None
    return [column.strip() for column in header]


def parse_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.strip())
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=TIMEZONE)
    return parsed.astimezone(TIMEZONE)


def _complete_lines(data: bytes, start: int) -> Iterable[tuple[int, int, bytes]]:
    """Yield complete physical CSV lines and leave an unfinished final line pending."""
    position = start
    for raw_line in data.splitlines(keepends=True):
        end = position + len(raw_line)
        if not raw_line.endswith((b"\n", b"\r")):
            break
        yield position, end, raw_line
        position = end


def initial_offset(path: Path, header: list[str], backfill_minutes: int, now: datetime) -> int:
    """Return a safe start offset, retaining only the selected recent window."""
    try:
        data = path.read_bytes()
    except OSError:
        return 0
    header_end = data.find(b"\n") + 1
    if header_end <= 0:
        return 0
    cutoff = now - timedelta(minutes=backfill_minutes)
    latest_safe_offset = header_end
    selected_offset: int | None = None
    for start, end, raw_line in _complete_lines(data[header_end:], header_end):
        latest_safe_offset = end
        row = parse_csv_line(raw_line)
        if row is None or len(row) != len(header):
            continue
        timestamp = parse_timestamp(row[header.index("timestamp")])
        if timestamp is not None and timestamp >= cutoff and selected_offset is None:
            selected_offset = start
    return selected_offset if selected_offset is not None else latest_safe_offset


def normalise_future_field(column: str) -> str | None:
    normalized = unicodedata.normalize("NFKD", column).encode("ascii", "ignore").decode("ascii").lower()
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized).strip("_")
    if not normalized:
        return None
    return f"csv_{normalized[:100]}"


def numeric_value(value: str, column: str) -> float | None:
    raw = value.strip()
    if not raw:
        return None
    try:
        number = float(raw.replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(number) or number in SENSOR_ERROR_VALUES:
        return None
    # La configuracion del observatorio usa -1 solo como error de lux.
    if column == "lux" and number == -1:
        return None
    return number


def row_to_fields(row: dict[str, str]) -> tuple[dict[str, float], datetime | None]:
    timestamp = parse_timestamp(row.get("timestamp", ""))
    if timestamp is None:
        return {}, None
    fields: dict[str, float] = {
        "observation_recorded": 1.0,
        "observation_timestamp_seconds": timestamp.timestamp(),
        "image_recorded": 1.0 if row.get("imagen", "").strip() else 0.0,
    }
    mode = row.get("mode", "").strip().upper()
    if mode in MODE_CODES:
        fields["acquisition_mode_code"] = MODE_CODES[mode]
    for column, value in row.items():
        if column in NON_NUMERIC_COLUMNS:
            continue
        numeric = numeric_value(value, column)
        if numeric is None:
            continue
        name = KNOWN_NUMERIC_FIELDS.get(column) or normalise_future_field(column)
        if name and name not in fields:
            fields[name] = numeric
    return fields, timestamp


def influx_escape_tag(value: str) -> str:
    return value.replace("\\", "\\\\").replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def influx_line(fields: dict[str, float], timestamp: datetime, station_id: str, measurement: str = MEASUREMENT) -> str:
    values = ",".join(f"{name}={format(number, '.12g')}" for name, number in sorted(fields.items()))
    timestamp_ns = int(timestamp.timestamp() * 1_000_000_000)
    return f"{measurement},station={influx_escape_tag(station_id)} {values} {timestamp_ns}"


def post_lines(config: Config, payload: str) -> None:
    token = base64.b64encode(f"{config.metrics_user_id}:{config.access_policy_token}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        config.metrics_url,
        data=payload.encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Basic {token}",
            "Content-Type": "text/plain; charset=utf-8",
            "User-Agent": "Estacion-AllSky-Grafana-Cloud/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=config.http_timeout_seconds) as response:
            if not 200 <= response.status < 300:
                raise SendError(f"Grafana Cloud respondio HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        raise SendError(f"Grafana Cloud respondio HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SendError("No se pudo conectar con Grafana Cloud") from exc


def _entry_is_current(entry: dict[str, object] | None, identity: dict[str, int], size: int) -> bool:
    if not entry:
        return False
    try:
        return (
            int(entry.get("device", -1)) == identity["device"]
            and int(entry.get("inode", -1)) == identity["inode"]
            and 0 <= int(entry.get("offset", -1)) <= size
        )
    except (TypeError, ValueError):
        return False


def process_csv(
    path: Path,
    config: Config,
    store: CursorStore,
    sender: Callable[[Config, str], None],
    logger: logging.Logger,
    now: datetime,
    is_newest: bool,
    dry_run: bool,
) -> CycleResult:
    """Read at most one bounded batch, advancing state only after a success."""
    result = CycleResult(files_seen=1)
    header = read_header(path)
    if header is None:
        logger.warning("CSV omitido por cabecera no valida: %s", path.name)
        return result
    try:
        identity = file_identity(path)
        size = path.stat().st_size
    except OSError as exc:
        logger.info("CSV no disponible temporalmente (%s): %s", path.name, exc)
        return result

    key = str(path.resolve())
    entry = store.files.get(key)
    if not _entry_is_current(entry, identity, size):
        offset = initial_offset(path, header, config.initial_backfill_minutes if is_newest else 0, now)
        entry = {**identity, "offset": offset, "header": header}
        store.files[key] = entry
        store.save()
        logger.info("Cursor inicializado para %s (sin reenviar historico completo)", path.name)
    else:
        offset = int(entry["offset"])

    try:
        with path.open("rb") as handle:
            handle.seek(offset)
            chunk = handle.read()
    except OSError as exc:
        logger.info("CSV no disponible temporalmente (%s): %s", path.name, exc)
        return result

    lines: list[str] = []
    next_offset = offset
    invalid_logged = 0
    for _, end, raw_line in _complete_lines(chunk, offset):
        next_offset = end
        parsed = parse_csv_line(raw_line)
        if parsed is None or len(parsed) != len(header):
            result.rows_skipped += 1
            if invalid_logged < 3:
                logger.warning("Fila CSV incompleta o invalida omitida en %s", path.name)
                invalid_logged += 1
            continue
        row = dict(zip(header, parsed))
        fields, timestamp = row_to_fields(row)
        if timestamp is None or not fields:
            result.rows_skipped += 1
            if invalid_logged < 3:
                logger.warning("Fila CSV con timestamp o valores no validos omitida en %s", path.name)
                invalid_logged += 1
            continue
        lines.append(influx_line(fields, timestamp, config.station_id))
        result.rows_sent += 1
        if len(lines) >= config.batch_max_rows:
            break

    if not lines:
        if next_offset > offset:
            entry["offset"] = next_offset
            store.save()
        if chunk and next_offset == offset:
            result.rows_waiting = 1
        return result

    payload = "\n".join(lines) + "\n"
    if dry_run:
        logger.info("Prueba en seco: %s filas preparadas desde %s; no se enviaron datos", len(lines), path.name)
    else:
        try:
            sender(config, payload)
        except SendError as exc:
            result.rows_waiting = len(lines)
            result.rows_sent = 0
            logger.warning("Envio aplazado (%s); se conservara el cursor para reintentar: %s", endpoint_host(config.metrics_url), exc)
            return result
    entry["offset"] = next_offset
    entry["last_success_at"] = datetime.now(TIMEZONE).isoformat(timespec="seconds")
    store.save()
    return result


def _brightness_fingerprint(row: dict[str, str]) -> str:
    """Identify a logical hourly result so a corrected window is resent once."""
    return "|".join(
        row.get(field, "").strip()
        for field in (
            "window_start",
            "brightness_global_moon_excluded",
            "quality_flag_global_moon_excluded",
            "brightness_zenith_moon_excluded",
            "quality_flag_zenith_moon_excluded",
        )
    )


def process_brightness_csv(
    path: Path,
    config: Config,
    store: CursorStore,
    sender: Callable[[Config, str], None],
    logger: logging.Logger,
    dry_run: bool,
) -> CycleResult:
    """Export valid hourly global and zenith brightness from the separate CSV.

    The hourly file is rewritten on each upsert, so a byte cursor is not safe.
    A logical key (file plus ``window_start``) preserves retries and also sends
    a corrected reprocessed window using its original scientific timestamp.
    """
    result = CycleResult(files_seen=1)
    try:
        with path.open("r", newline="", encoding="utf-8-sig") as source:
            rows = list(csv.DictReader(source))
    except (OSError, csv.Error) as exc:
        logger.info("CSV horario de brillo no disponible temporalmente (%s): %s", path.name, exc)
        return result

    required = {"window_start"}
    if not rows:
        return result
    if not required.issubset(rows[0]):
        logger.warning("CSV de brillo omitido por cabecera no valida: %s", path.name)
        return result

    pending_state: dict[str, str] = {}
    pending_lines: list[tuple[str, str, str]] = []
    resolved_path = str(path.resolve())
    for row in sorted(rows, key=lambda item: item.get("window_start", "")):
        window_start = row.get("window_start", "").strip()
        if not window_start:
            continue
        key = f"{resolved_path}|{window_start}"
        fingerprint = _brightness_fingerprint(row)
        if store.brightness_rows.get(key) == fingerprint:
            continue
        timestamp = parse_timestamp(window_start)
        fields: dict[str, float] = {}
        if row.get("quality_flag_global_moon_excluded", "").strip() == "VALID":
            value = numeric_value(
                row.get("brightness_global_moon_excluded", ""),
                "brightness_global_moon_excluded",
            )
            if value is not None:
                fields["global_lunar_excluded_instrumental"] = value
        if row.get("quality_flag_zenith_moon_excluded", "").strip() == "VALID":
            value = numeric_value(
                row.get("brightness_zenith_moon_excluded", ""),
                "brightness_zenith_moon_excluded",
            )
            if value is not None:
                fields["zenith_lunar_excluded_instrumental"] = value
        if timestamp is None or not fields:
            # Remember invalid windows too, but let a later reprocess resend them
            # if a valid global or zenith value becomes available.
            pending_state[key] = fingerprint
            continue
        line = influx_line(
            fields,
            timestamp,
            config.station_id,
            measurement=BRIGHTNESS_MEASUREMENT,
        )
        pending_lines.append((key, fingerprint, line))
        if len(pending_lines) >= config.batch_max_rows:
            break

    if not pending_lines:
        if pending_state:
            store.brightness_rows.update(pending_state)
            store.save()
        return result

    payload = "\n".join(line for _key, _fingerprint, line in pending_lines) + "\n"
    if dry_run:
        logger.info("Prueba en seco: %s ventanas horarias de brillo preparadas desde %s", len(pending_lines), path.name)
    else:
        try:
            sender(config, payload)
        except SendError as exc:
            result.rows_waiting = len(pending_lines)
            logger.warning("Envio de brillo aplazado; se reintentara: %s", endpoint_host(config.metrics_url))
            return result
    pending_state.update({key: fingerprint for key, fingerprint, _line in pending_lines})
    store.brightness_rows.update(pending_state)
    store.save()
    result.rows_sent = len(pending_lines)
    return result


def run_cycle(
    config: Config,
    store: CursorStore,
    sender: Callable[[Config, str], None],
    logger: logging.Logger,
    now: datetime | None = None,
    dry_run: bool = False,
) -> CycleResult:
    now = now or datetime.now(TIMEZONE)
    store.prune_missing_files(now, config.cursor_missing_file_retention_days, logger)
    csvs = discover_csvs(config.observations_root)
    available_with_mtime: list[tuple[Path, int]] = []
    for path in csvs:
        try:
            available_with_mtime.append((path, path.stat().st_mtime_ns))
        except OSError:
            logger.info("CSV desaparecio temporalmente antes de leerse: %s", path.name)
    total = CycleResult()
    if available_with_mtime:
        csvs = [path for path, _ in available_with_mtime]
        newest = max(available_with_mtime, key=lambda item: item[1])[0]
        for path in csvs:
            partial = process_csv(path, config, store, sender, logger, now, path == newest, dry_run)
            total.files_seen += partial.files_seen
            total.rows_sent += partial.rows_sent
            total.rows_skipped += partial.rows_skipped
            total.rows_waiting += partial.rows_waiting
            # Una sola tanda por ciclo conserva CPU, RAM y red para la adquisicion.
            if partial.rows_sent or partial.rows_waiting:
                break

    brightness_csvs = discover_brightness_csvs(config.observations_root)
    if brightness_csvs:
        try:
            newest_brightness = max(brightness_csvs, key=lambda path: path.stat().st_mtime_ns)
        except OSError:
            newest_brightness = brightness_csvs[-1]
        partial = process_brightness_csv(
            newest_brightness, config, store, sender, logger, dry_run
        )
        total.files_seen += partial.files_seen
        total.rows_sent += partial.rows_sent
        total.rows_skipped += partial.rows_skipped
        total.rows_waiting += partial.rows_waiting
    elif not available_with_mtime:
        logger.info("Aun no hay CSV de observaciones ni de brillo disponibles en %s", config.observations_root)
    return total


def check_config_command(config_path: Path, require_credentials: bool, require_source: bool) -> int:
    try:
        config = load_config(config_path)
    except ConfigurationError as exc:
        print(f"ERROR de configuracion: {exc}")
        return 2
    issues = validate_config(config, require_credentials=require_credentials, require_source=require_source)
    if issues:
        for issue in issues:
            print(f"ERROR de configuracion: {issue}")
        return 2
    print("Configuracion valida.")
    print(f"- Estacion: {config.station_id}")
    print(f"- Destino HTTPS: {endpoint_host(config.metrics_url)}")
    print(f"- Observaciones: {config.observations_root}")
    print(f"- Envio habilitado: {'si' if config.enabled else 'no'}")
    return 0


def test_connection(config: Config, logger: logging.Logger) -> int:
    issues = validate_config(config, require_credentials=True, require_source=False)
    if issues:
        for issue in issues:
            logger.error("Configuracion invalida: %s", issue)
        return 2
    now = datetime.now(TIMEZONE)
    line = influx_line({"connection": 1.0}, now, config.station_id, TEST_MEASUREMENT) + "\n"
    try:
        post_lines(config, line)
    except SendError as exc:
        logger.error("No se pudo validar la conexion con %s: %s", endpoint_host(config.metrics_url), exc)
        return 1
    logger.info("Conexion validada con %s. Se envio una unica metrica de prueba sin secretos.", endpoint_host(config.metrics_url))
    return 0


def status_command(config: Config, logger: logging.Logger) -> int:
    store = CursorStore(config.state_path)
    store.load(logger)
    print(f"Modulo: {'habilitado' if config.enabled else 'deshabilitado por configuracion'}")
    print(f"Estacion: {config.station_id}")
    print(f"CSV observados con cursor: {len(store.files)}")
    print(f"Archivo de estado: {config.state_path}")
    print(f"Log rotativo: {config.log_path}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Exportador opcional de CSV all-sky a Grafana Cloud.")
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("GRAFANA_CONFIG_FILE", DEFAULT_CONFIG_PATH)))
    parser.add_argument("--check-config", action="store_true", help="Valida configuracion, incluidas las credenciales requeridas.")
    parser.add_argument("--test-connection", action="store_true", help="Envia una unica metrica de prueba segura.")
    parser.add_argument("--once", action="store_true", help="Ejecuta un ciclo de lectura y envio.")
    parser.add_argument("--daemon", action="store_true", help="Ejecuta ciclos ligeros hasta recibir una parada de systemd.")
    parser.add_argument("--dry-run", action="store_true", help="Lee y transforma CSV, pero nunca abre una conexion de red.")
    parser.add_argument("--status", action="store_true", help="Muestra un resumen local sin secretos.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if sum(bool(value) for value in (args.check_config, args.test_connection, args.once, args.daemon, args.status)) != 1:
        print("ERROR: seleccione exactamente una accion: --check-config, --test-connection, --once, --daemon o --status")
        return 2
    try:
        config = load_config(args.config)
    except ConfigurationError as exc:
        print(f"ERROR de configuracion: {exc}")
        return 2

    logger = setup_logger(config)
    if args.check_config:
        return check_config_command(args.config, require_credentials=True, require_source=True)
    if args.status:
        return status_command(config, logger)
    if args.test_connection:
        return test_connection(config, logger)

    # dry-run permite comprobar una muestra local incluso antes de introducir
    # credenciales o activar el modulo.
    issues = validate_config(
        config,
        require_credentials=not args.dry_run,
        require_source=True,
    )
    if issues:
        for issue in issues:
            logger.error("Configuracion invalida: %s", issue)
        return 2
    if not config.enabled and not args.dry_run:
        logger.info("Grafana Cloud esta desactivado por configuracion; no se enviara nada.")
        return 0

    store = CursorStore(config.state_path)
    store.load(logger)
    if args.once:
        result = run_cycle(config, store, post_lines, logger, dry_run=args.dry_run)
        logger.info(
            "Ciclo terminado: CSV=%s, filas_enviadas=%s, omitidas=%s, pendientes=%s",
            result.files_seen,
            result.rows_sent,
            result.rows_skipped,
            result.rows_waiting,
        )
        return 0

    logger.info("Servicio Grafana Cloud iniciado; intervalo=%ss", config.send_interval_seconds)
    while True:
        try:
            result = run_cycle(config, store, post_lines, logger)
            if result.rows_sent or result.rows_skipped or result.rows_waiting:
                logger.info(
                    "Ciclo: CSV=%s, filas_enviadas=%s, omitidas=%s, pendientes=%s",
                    result.files_seen,
                    result.rows_sent,
                    result.rows_skipped,
                    result.rows_waiting,
                )
        except Exception:
            # La rama auxiliar nunca deja que un error imprevisto afecte a la
            # adquisicion. systemd aplica un reinicio lento solo si el proceso
            # llega a terminar por otro motivo.
            logger.exception("Error no esperado en la rama auxiliar de Grafana; se reintentara en el siguiente ciclo")
        time.sleep(config.send_interval_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
