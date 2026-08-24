"""Sensores BME280 interior y exterior, independientes y opcionales."""

from __future__ import annotations

from app import config
from ..utils import warning_with_cooldown


def _error_values():
    return (config.SENSOR_ERROR_VALUE,) * 3


def initialize(logger):
    """Inicializar únicamente los BME280 habilitados en la configuración."""
    state = {"bus": None, "calibrations": {"ext": None, "int": None}}
    enabled = {
        "ext": config.ENABLE_BME280_EXTERNAL,
        "int": config.ENABLE_BME280_INTERNAL,
    }
    if not any(enabled.values()):
        return state

    try:
        import bme280
        from smbus2 import SMBus

        bus = SMBus(config.BME_BUS)
    except Exception as exc:
        warning_with_cooldown(logger, "bme280_bus", "BME280 no disponible: %s", exc)
        return state

    state["bus"] = bus
    for label, address in (("ext", config.BME_ADDRESS_EXT), ("int", config.BME_ADDRESS_INT)):
        if not enabled[label]:
            continue
        try:
            state["calibrations"][label] = bme280.load_calibration_params(bus, address)
            logger.info("BME280 %s detectado en 0x%02X", label, address)
        except Exception as exc:
            warning_with_cooldown(
                logger,
                f"bme280_calibration_{label}",
                "BME280 %s no disponible: %s",
                label,
                exc,
            )
    return state


def _read_one(state, label, address, enabled, logger):
    if not enabled or state["bus"] is None:
        return _error_values()
    calibration = state["calibrations"].get(label)
    if calibration is None:
        return _error_values()
    try:
        import bme280

        sample = bme280.sample(state["bus"], address, calibration)
        return round(sample.temperature, 2), round(sample.humidity, 2), round(sample.pressure, 2)
    except Exception as exc:
        warning_with_cooldown(logger, f"bme280_read_{label}", "No se pudo leer BME280 %s: %s", label, exc)
        return _error_values()


def read(state, logger):
    """Devolver las seis medidas ambientales con el esquema estable del CSV."""
    external = _read_one(
        state, "ext", config.BME_ADDRESS_EXT, config.ENABLE_BME280_EXTERNAL, logger
    )
    internal = _read_one(
        state, "int", config.BME_ADDRESS_INT, config.ENABLE_BME280_INTERNAL, logger
    )
    return {
        "temperatura_ext": external[0],
        "humedad_ext": external[1],
        "presion_ext": external[2],
        "temperatura_int": internal[0],
        "humedad_int": internal[1],
        "presion_int": internal[2],
    }
