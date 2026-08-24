from collections import deque
import math
import threading
import time

from app import config
from ..utils import warning_with_cooldown


WIND_MEASUREMENT_KEYS = (
    "wind_speed_kt",
    "wind_gust_kt",
    "wind_sample_seconds",
    "wind_pulse_count",
    "wind_direction_deg",
    "wind_direction_cardinal",
)


def get_wind_error_measurements():
    """Return sentinel wind values when wind sensors are disabled/unavailable."""
    error = config.WIND_ERROR_VALUE
    return {
        "wind_speed_kt": error,
        "wind_gust_kt": error,
        "wind_sample_seconds": error,
        "wind_pulse_count": error,
        "wind_direction_deg": config.WIND_DIRECTION_ERROR_VALUE,
        "wind_direction_cardinal": config.WIND_DIRECTION_UNKNOWN,
    }


def degrees_to_cardinal(degrees):
    """Convert a compass angle in degrees to an 8-point cardinal label."""
    if degrees == config.WIND_DIRECTION_ERROR_VALUE or degrees is None:
        return config.WIND_DIRECTION_UNKNOWN

    directions = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    index = int((degrees % 360 + 22.5) // 45) % len(directions)
    return directions[index]


def direction_from_voltage(voltage, calibration_table=None):
    """Return the calibrated wind direction nearest to an ADC voltage."""
    if voltage == config.WIND_ERROR_VALUE or voltage is None:
        return config.WIND_DIRECTION_ERROR_VALUE

    if calibration_table is None:
        calibration_table = config.WIND_VANE_CALIBRATION_TABLE

    if not calibration_table:
        return config.WIND_DIRECTION_ERROR_VALUE

    nearest_voltage = min(
        calibration_table,
        key=lambda calibrated_voltage: abs(calibrated_voltage - voltage),
    )
    return calibration_table[nearest_voltage]


def calculate_anemometer_speed_kt(pulse_count, sample_seconds):
    """Convert reed-switch pulses to wind speed in knots using calibration."""
    if (
        pulse_count is None
        or sample_seconds is None
        or sample_seconds <= 0
        or config.ANEMOMETER_PULSES_PER_REVOLUTION <= 0
        or config.ANEMOMETER_CALIBRATION_FACTOR is None
    ):
        return config.WIND_ERROR_VALUE

    revolutions = pulse_count / config.ANEMOMETER_PULSES_PER_REVOLUTION
    revolutions_per_second = revolutions / sample_seconds
    speed_ms = revolutions_per_second * config.ANEMOMETER_CALIBRATION_FACTOR
    speed_kt = speed_ms * 1.943844
    # Publicar como AEMET: nudos enteros. Se usa redondeo aritmetico
    # (0.5 hacia arriba), no el redondeo bancario de round() de Python.
    return int(math.floor(speed_kt + 0.5))


def _record_anemometer_pulse(state, now=None):
    """Record one reed closure and update the rolling gust counter."""
    now = time.monotonic() if now is None else float(now)
    window_seconds = config.ANEMOMETER_GUST_WINDOW_SECONDS
    with state["anemometer_lock"]:
        recent = state["anemometer_recent_pulses"]
        cutoff = now - window_seconds
        while recent and recent[0] <= cutoff:
            recent.popleft()
        recent.append(now)
        state["anemometer_pulse_count"] += 1
        state["anemometer_gust_pulse_count"] = max(
            state["anemometer_gust_pulse_count"], len(recent)
        )


def _snapshot_anemometer(state, now=None):
    """Atomically consume one reporting interval without stopping GPIO counts."""
    now = time.monotonic() if now is None else float(now)
    with state["anemometer_lock"]:
        started = state["anemometer_interval_started"]
        elapsed = now - started
        pulse_count = state["anemometer_pulse_count"]
        gust_pulse_count = state["anemometer_gust_pulse_count"]
        state["anemometer_interval_started"] = now
        state["anemometer_pulse_count"] = 0
        state["anemometer_gust_pulse_count"] = 0

        # Retain at most three seconds so a gust crossing a CSV boundary is
        # not cut artificially. It only becomes a new maximum after a pulse.
        recent = state["anemometer_recent_pulses"]
        cutoff = now - config.ANEMOMETER_GUST_WINDOW_SECONDS
        while recent and recent[0] <= cutoff:
            recent.popleft()

    speed_kt = calculate_anemometer_speed_kt(pulse_count, elapsed)
    if elapsed >= config.ANEMOMETER_GUST_WINDOW_SECONDS:
        gust_kt = calculate_anemometer_speed_kt(
            gust_pulse_count,
            config.ANEMOMETER_GUST_WINDOW_SECONDS,
        )
    else:
        gust_kt = config.WIND_ERROR_VALUE
    return {
        "wind_speed_kt": speed_kt,
        "wind_gust_kt": gust_kt,
        "wind_sample_seconds": round(elapsed, 2),
        "wind_pulse_count": pulse_count,
    }


def initialize_wind_sensors(logger):
    """Prepare wind sensor state without touching hardware while disabled."""
    state = {
        "enabled": config.WIND_SENSOR_ENABLED,
        "anemometer_enabled": (
            config.WIND_SENSOR_ENABLED and config.ANEMOMETER_ENABLED
        ),
        "wind_vane_enabled": (
            config.WIND_SENSOR_ENABLED and config.WIND_VANE_ENABLED
        ),
        "wind_vane_adc": None,
        "anemometer_button": None,
        "anemometer_lock": threading.Lock(),
        "anemometer_interval_started": time.monotonic(),
        "anemometer_pulse_count": 0,
        "anemometer_recent_pulses": deque(),
        "anemometer_gust_pulse_count": 0,
    }

    if not config.WIND_SENSOR_ENABLED:
        return state

    if state["anemometer_enabled"]:
        try:
            from gpiozero import Button

            button = Button(
                config.ANEMOMETER_GPIO_PIN,
                pull_up=True,
                bounce_time=config.ANEMOMETER_DEBOUNCE_MS / 1000.0,
            )
            button.when_pressed = lambda: _record_anemometer_pulse(state)
            state["anemometer_button"] = button
            logger.info(
                "Anemometro WH-SP-WS01 activo | GPIO=%s | cierres/vuelta=%s | "
                "factor=%.6f m/s por vuelta/s | racha=%.1fs",
                config.ANEMOMETER_GPIO_PIN,
                config.ANEMOMETER_PULSES_PER_REVOLUTION,
                config.ANEMOMETER_CALIBRATION_FACTOR,
                config.ANEMOMETER_GUST_WINDOW_SECONDS,
            )
        except Exception as exc:
            warning_with_cooldown(
                logger,
                "anemometer_initialize",
                "No se pudo iniciar el anemometro en GPIO %s: %s",
                config.ANEMOMETER_GPIO_PIN,
                exc,
            )

    if state["wind_vane_enabled"]:
        warning_with_cooldown(
            logger,
            "wind_vane_not_implemented",
            "Veleta ADS1115 activada en configuracion, pero la lectura real "
            "aun no esta implementada. Se usaran valores de error.",
        )

    return state


def read_anemometer(state, logger):
    """Return interval mean and maximum rolling three-second gust."""
    if not state.get("anemometer_enabled"):
        return {}

    if state.get("anemometer_button") is None:
        warning_with_cooldown(
            logger,
            "anemometer_unavailable",
            "Anemometro habilitado pero no disponible; se usaran valores de error.",
        )
        return {}
    return _snapshot_anemometer(state)


def read_wind_vane(state, logger):
    """Read wind-vane values or return sentinels until ADS1115 is added."""
    if not state.get("wind_vane_enabled"):
        return {}

    warning_with_cooldown(
        logger,
        "wind_vane_read_not_implemented",
        "Lectura ADS1115 de veleta pendiente. Se usaran valores de error.",
    )
    return {}


def read_wind(state, logger):
    """Read wind measurements without failing acquisition on unavailable hardware."""
    measurements = get_wind_error_measurements()

    if not state.get("enabled"):
        return measurements

    measurements.update(read_anemometer(state, logger))
    measurements.update(read_wind_vane(state, logger))
    return measurements
