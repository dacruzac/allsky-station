import logging
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import config
from app.modules.noches import ensure_night, night_id_for_datetime


_OBSERVATORY_FILE_HANDLER = None
_OBSERVATORY_LOG_PATH = None
_CONSOLE_HANDLER = None
_WARNING_LAST_EMITTED = {}


def ensure_directories():
    """Create the directories required by the observatory."""
    config.ensure_runtime_directories()


def get_nightly_log_file(timestamp=None):
    """Return the log file path for the current observation night."""
    if timestamp is None:
        timestamp = datetime.now()

    if not config.NIGHTLY_LOG_ENABLED:
        return config.LOG_FILE

    night = get_observation_night_date(timestamp).isoformat()
    filename = config.NIGHTLY_LOG_FILENAME_FORMAT.format(night=night)
    return os.path.join(config.LOG_DIR, filename)


def _get_formatter():
    """Return the configured logging formatter."""
    return logging.Formatter(config.LOG_FORMAT)


def _ensure_console_handler(logger, formatter):
    """Ensure the observatory logger has one console handler."""
    global _CONSOLE_HANDLER

    if _CONSOLE_HANDLER is None:
        _CONSOLE_HANDLER = logging.StreamHandler()
        _CONSOLE_HANDLER.setFormatter(formatter)
        logger.addHandler(_CONSOLE_HANDLER)


def _set_file_handler(logger, log_file, formatter):
    """Replace the observatory file handler when the nightly log changes."""
    global _OBSERVATORY_FILE_HANDLER, _OBSERVATORY_LOG_PATH

    if _OBSERVATORY_LOG_PATH == log_file and _OBSERVATORY_FILE_HANDLER:
        return

    if _OBSERVATORY_FILE_HANDLER is not None:
        logger.removeHandler(_OBSERVATORY_FILE_HANDLER)
        _OBSERVATORY_FILE_HANDLER.close()

    _OBSERVATORY_FILE_HANDLER = logging.FileHandler(log_file)
    _OBSERVATORY_FILE_HANDLER.setFormatter(formatter)
    logger.addHandler(_OBSERVATORY_FILE_HANDLER)
    _OBSERVATORY_LOG_PATH = log_file


def setup_logging(log_file=None):
    """Configure file and console logging for the observatory."""
    ensure_directories()

    level = getattr(logging, config.LOG_LEVEL.upper(), logging.INFO)
    formatter = _get_formatter()
    logger = logging.getLogger("observatorio")
    logger.setLevel(level)
    logger.propagate = False

    if log_file is None:
        log_file = get_nightly_log_file()

    _ensure_console_handler(logger, formatter)
    _set_file_handler(logger, log_file, formatter)

    return logger


def refresh_nightly_logging(logger=None, timestamp=None):
    """Switch the file handler when the observation night changes."""
    if logger is None:
        logger = logging.getLogger("observatorio")

    formatter = _get_formatter()
    _set_file_handler(logger, get_nightly_log_file(timestamp), formatter)
    return logger


def warning_with_cooldown(logger, key, message, *args):
    """Log a repeated warning at most once per configured cooldown window."""
    now = time.time()
    cooldown = config.REPEATED_WARNING_COOLDOWN_MINUTES * 60
    last_emitted = _WARNING_LAST_EMITTED.get(key)

    if last_emitted is not None and now - last_emitted < cooldown:
        return

    _WARNING_LAST_EMITTED[key] = now
    logger.warning(message, *args)


def validate_config():
    """Validate configuration values that can break acquisition timing."""
    interval = config.ACQUISITION_INTERVAL_MINUTES

    if not isinstance(interval, int):
        raise ValueError("ACQUISITION_INTERVAL_MINUTES debe ser un entero")

    if interval <= 0:
        raise ValueError("ACQUISITION_INTERVAL_MINUTES debe ser mayor que cero")

    minutes_per_day = 24 * 60
    if minutes_per_day % interval != 0:
        raise ValueError(
            "ACQUISITION_INTERVAL_MINUTES debe dividir exactamente 1440 minutos"
        )

    if config.CLOUD_COVER_IMAGE_SIZE <= 0:
        raise ValueError("SCIENCE_IMAGE_SIZE_PX debe ser mayor que cero")
    if not 0 <= config.CLOUD_COVER_MIN_ALTITUDE_DEG < 90:
        raise ValueError("SCIENCE_MIN_ALTITUDE_DEG debe estar entre 0 y 90")
    for name in (
        "METEOR_DETECTION_SKY_RADIUS_FRACTION",
        "METEOR_DETECTION_TWILIGHT_SKY_RADIUS_FRACTION",
    ):
        if not 0 < getattr(config, name) <= 0.5:
            raise ValueError(f"{name} debe estar entre 0 (excluido) y 0.5")

    for name in (
        "NIGHT_SHUTTER_US",
        "MORNING_TWILIGHT_START_SHUTTER_US",
        "MORNING_TWILIGHT_END_SHUTTER_US",
        "EVENING_TWILIGHT_START_SHUTTER_US",
        "EVENING_TWILIGHT_END_SHUTTER_US",
    ):
        if getattr(config, name) <= 0:
            raise ValueError(f"{name} debe ser mayor que cero")
    for name in (
        "NIGHT_GAIN",
        "MORNING_TWILIGHT_START_GAIN",
        "MORNING_TWILIGHT_END_GAIN",
        "EVENING_TWILIGHT_START_GAIN",
        "EVENING_TWILIGHT_END_GAIN",
    ):
        if getattr(config, name) <= 0:
            raise ValueError(f"{name} debe ser mayor que cero")

    if config.WIND_SENSOR_ENABLED and config.ANEMOMETER_ENABLED:
        if config.ANEMOMETER_GPIO_PIN < 0:
            raise ValueError("ANEMOMETER_GPIO_PIN debe ser un GPIO valido")
        if config.ANEMOMETER_PULSES_PER_REVOLUTION <= 0:
            raise ValueError("ANEMOMETER_PULSES_PER_REVOLUTION debe ser mayor que cero")
        if config.ANEMOMETER_CALIBRATION_FACTOR <= 0:
            raise ValueError("ANEMOMETER_CALIBRATION_FACTOR debe ser mayor que cero")
        if config.ANEMOMETER_GUST_WINDOW_SECONDS <= 0:
            raise ValueError("ANEMOMETER_GUST_WINDOW_SECONDS debe ser mayor que cero")
        if config.ANEMOMETER_DEBOUNCE_MS < 0:
            raise ValueError("ANEMOMETER_DEBOUNCE_MS no puede ser negativo")

    method = config.MODE_DEFINITION_METHOD
    if method not in {"time", "solar_altitude"}:
        raise ValueError(
            "MODE_DEFINITION_METHOD debe ser 'time' o 'solar_altitude'"
        )

    if method == "solar_altitude":
        try:
            night_altitude = float(config.NIGHT_SOLAR_ALTITUDE_DEG)
            twilight_altitude = float(config.TWILIGHT_SOLAR_ALTITUDE_DEG)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "Los umbrales solares deben ser números"
            ) from exc
        if not night_altitude < twilight_altitude < 0:
            raise ValueError(
                "Los umbrales solares deben cumplir NIGHT < TWILIGHT < 0"
            )


def seconds_until_next_cycle(now=None, interval_minutes=None):
    """Return the seconds remaining until the next clock-aligned cycle."""
    if now is None:
        now = datetime.now()

    if interval_minutes is None:
        interval_minutes = config.ACQUISITION_INTERVAL_MINUTES

    interval_seconds = interval_minutes * 60
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elapsed_seconds = (now - midnight).total_seconds()
    next_cycle_number = int(elapsed_seconds // interval_seconds) + 1
    next_cycle = midnight + timedelta(
        seconds=next_cycle_number * interval_seconds
    )

    return max((next_cycle - now).total_seconds(), 0)


def wait_until_next_cycle():
    """Sleep until the next acquisition cycle without accumulating drift."""
    time.sleep(seconds_until_next_cycle())


def get_observation_night_date(timestamp):
    """Return the date that identifies the observation-night folder."""
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=ZoneInfo(config.TIMEZONE))
    else:
        timestamp = timestamp.astimezone(ZoneInfo(config.TIMEZONE))
    return datetime.fromisoformat(night_id_for_datetime(timestamp)).date()


def get_image_paths(timestamp):
    """Return the image in the new night unit and its CSV-safe filename."""
    night_id = night_id_for_datetime(timestamp)
    paths = ensure_night(night_id)
    filename = f"{timestamp.strftime(config.IMAGE_FILENAME_FORMAT)}.jpg"
    return str(paths.images / filename), filename
