#!/usr/bin/env python3
"""Lanzar la calibración geométrica con el emplazamiento de la estación."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo


ENVIRONMENT_KEYS = {
    "latitude_deg": "ALLSKY_CALIBRATION_LATITUDE",
    "longitude_deg": "ALLSKY_CALIBRATION_LONGITUDE",
    "elevation_m": "ALLSKY_CALIBRATION_ELEVATION_M",
    "timezone": "ALLSKY_CALIBRATION_TIMEZONE",
}


def load_station(path: Path) -> dict:
    """Leer y validar los datos mínimos que afectan a la geometría celeste."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"No se pudo leer {path}: {error}") from error
    missing = [name for name in ENVIRONMENT_KEYS if name not in payload]
    if missing:
        raise ValueError("Faltan campos en la estación: " + ", ".join(missing))
    latitude = float(payload["latitude_deg"])
    longitude = float(payload["longitude_deg"])
    elevation = float(payload["elevation_m"])
    timezone = str(payload["timezone"]).strip()
    if not -90 <= latitude <= 90:
        raise ValueError("latitude_deg debe estar entre -90 y 90")
    if not -180 <= longitude <= 180:
        raise ValueError("longitude_deg debe estar entre -180 y 180")
    if not -500 <= elevation <= 9000:
        raise ValueError("elevation_m queda fuera del intervalo admitido")
    try:
        ZoneInfo(timezone)
    except Exception as error:
        raise ValueError(f"Zona horaria IANA no válida: {timezone}") from error
    return {
        "latitude_deg": latitude,
        "longitude_deg": longitude,
        "elevation_m": elevation,
        "timezone": timezone,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--station-config",
        type=Path,
        required=True,
        help="JSON con latitud, longitud, elevación y zona horaria de la instalación",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        station = load_station(args.station_config.expanduser().resolve())
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    for name, env_name in ENVIRONMENT_KEYS.items():
        os.environ[env_name] = str(station[name])

    # La importación es deliberadamente tardía: los módulos geométricos leen
    # estos valores al inicializarse y nunca deben usar otro emplazamiento.
    from night_calibration_app import main as run_application

    return int(run_application() or 0)


if __name__ == "__main__":
    raise SystemExit(main())
