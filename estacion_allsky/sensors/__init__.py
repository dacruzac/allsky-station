"""Registro de sensores opcionales de la estación All-Sky."""

from .registry import configure_for_mode, initialize_sensors, read_all

__all__ = ("configure_for_mode", "initialize_sensors", "read_all")
