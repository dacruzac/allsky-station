"""Temperatura de CPU de Raspberry Pi, opcional."""

from __future__ import annotations

import subprocess

from app import config


def initialize(_logger):
    return {"enabled": config.ENABLE_CPU_TEMPERATURE}


def read(state, _logger):
    if not state["enabled"]:
        return {"cpu_temp": config.SENSOR_ERROR_VALUE}
    try:
        raw_value = subprocess.check_output(config.CPU_TEMPERATURE_COMMAND).decode()
        return {"cpu_temp": round(float(raw_value.replace("temp=", "").replace("'C", "")), 2)}
    except Exception:
        return {"cpu_temp": config.SENSOR_ERROR_VALUE}
