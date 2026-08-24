"""Sensor de iluminancia TSL2591, opcional y configurado por modo."""

from __future__ import annotations

import time

from app import config
from ..utils import warning_with_cooldown


MODE_SETTINGS = {
    config.MODE_DAY: ("LOW", "GAIN_LOW", "INTEGRATIONTIME_100MS", 100),
    config.MODE_TWILIGHT: ("MED", "GAIN_MED", "INTEGRATIONTIME_200MS", 200),
    config.MODE_NIGHT: ("MAX", "GAIN_MAX", "INTEGRATIONTIME_600MS", 600),
}


def initialize(logger):
    state = {"enabled": config.ENABLE_TSL2591, "sensor": None, "driver": None, "mode": None, "settings": None, "status": "DISABLED"}
    if not state["enabled"]:
        return state
    try:
        import adafruit_tsl2591
        import board
        import busio

        state["sensor"] = adafruit_tsl2591.TSL2591(busio.I2C(board.SCL, board.SDA))
        state["driver"] = adafruit_tsl2591
        state["status"] = "NOT_CONFIGURED"
        logger.info("TSL2591 detectado")
    except Exception as exc:
        warning_with_cooldown(logger, "tsl2591_unavailable", "TSL2591 no disponible: %s", exc)
        state["status"] = "NOT_AVAILABLE"
    return state


def _settings_for_mode(mode):
    gain_name, gain_attribute, integration_attribute, integration_ms = MODE_SETTINGS[mode]
    return {
        "gain": gain_name,
        "gain_attribute": gain_attribute,
        "integration_attribute": integration_attribute,
        "integration_ms": integration_ms,
    }


def configure(state, mode, logger):
    if state["mode"] == mode:
        return state["settings"]
    if not state["enabled"]:
        state["mode"] = mode
        state["settings"] = None
        return None
    settings = _settings_for_mode(mode)
    sensor, driver = state["sensor"], state["driver"]
    if sensor is not None and driver is not None:
        try:
            sensor.gain = getattr(driver, settings["gain_attribute"])
            sensor.integration_time = getattr(driver, settings["integration_attribute"])
            time.sleep(settings["integration_ms"] / 1000)
        except Exception as exc:
            warning_with_cooldown(logger, "tsl2591_configure", "No se pudo configurar TSL2591 para %s: %s", mode, exc)
            state["status"] = "CONFIG_ERROR"
    state["mode"] = mode
    state["settings"] = settings
    return settings


def _reading(settings, status, lux=None, channel_0=None, channel_1=None):
    return {
        "lux": lux,
        "light_ch0": channel_0,
        "light_ch1": channel_1,
        "light_gain": settings.get("gain") if settings else None,
        "light_integration_ms": settings.get("integration_ms") if settings else None,
        "light_status": status,
    }


def read(state, logger):
    if not state["enabled"]:
        return _reading(state["settings"], "DISABLED")
    if state["sensor"] is None:
        return _reading(state["settings"], "NOT_AVAILABLE")
    try:
        channel_0, channel_1 = state["sensor"].raw_luminosity
        lux = state["sensor"].lux
        if lux is None:
            return _reading(state["settings"], "READ_ERROR")
        status = "OK"
        if state["status"] not in {"OK", "NOT_CONFIGURED"}:
            logger.info("TSL2591 recuperado tras estado %s", state["status"])
        state["status"] = status
        return _reading(state["settings"], status, round(lux, 4), channel_0, channel_1)
    except Exception as exc:
        status = "SATURATED" if "overflow" in str(exc).lower() or "saturat" in str(exc).lower() else "READ_ERROR"
        warning_with_cooldown(logger, f"tsl2591_read_{status.lower()}", "Lectura TSL2591 %s: %s", status, exc)
        state["status"] = status
        return _reading(state["settings"], status)
