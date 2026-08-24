"""Registro que aísla los sensores opcionales del bucle de adquisición."""

from __future__ import annotations

from . import bme280, cpu, tsl2591, wind


def initialize_sensors(logger):
    """Inicializar cada módulo sin exigir hardware no habilitado."""
    return {
        "bme280": bme280.initialize(logger),
        "tsl2591": tsl2591.initialize(logger),
        "cpu": cpu.initialize(logger),
        "wind": wind.initialize_wind_sensors(logger),
    }


def configure_for_mode(sensor_state, mode, logger):
    """Aplicar los ajustes dependientes del modo solo al TSL2591."""
    return tsl2591.configure(sensor_state["tsl2591"], mode, logger)


def read_all(sensor_state, logger):
    """Combinar las medidas con las mismas claves que consume el CSV."""
    measurements = {}
    measurements.update(bme280.read(sensor_state["bme280"], logger))
    measurements.update(tsl2591.read(sensor_state["tsl2591"], logger))
    measurements.update(cpu.read(sensor_state["cpu"], logger))
    measurements.update(wind.read_wind(sensor_state["wind"], logger))
    return measurements
