#!/usr/bin/env python3
"""Validar un perfil de estación sin iniciar la adquisición."""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import sys
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configuracion" / "estacion-allsky.env"


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"{path}:{number}: se esperaba NOMBRE=valor")
        name, value = line.split("=", 1)
        values[name.strip()] = value.strip().strip('"').strip("'")
    return values


def enabled(values: dict[str, str], name: str, default: bool = False) -> bool:
    raw = values.get(name, str(default)).strip().lower()
    if raw in {"true", "1", "yes", "si", "sí"}:
        return True
    if raw in {"false", "0", "no"}:
        return False
    raise ValueError(f"{name} debe ser true o false")


def validate(values: dict[str, str], skip_hardware: bool = False) -> list[str]:
    errors: list[str] = []
    required = (
        "ESTACION_ALLSKY_PROJECT_ROOT",
        "ESTACION_ALLSKY_OBSERVATIONS_ROOT",
        "ESTACION_ALLSKY_STATION_NAME",
        "ESTACION_ALLSKY_TIMEZONE",
        "ESTACION_ALLSKY_LATITUDE",
        "ESTACION_ALLSKY_LONGITUDE",
        "ESTACION_ALLSKY_ELEVATION_M",
    )
    for name in required:
        if not values.get(name, "").strip():
            errors.append(f"falta {name}")
    for name in ("ESTACION_ALLSKY_PROJECT_ROOT", "ESTACION_ALLSKY_OBSERVATIONS_ROOT"):
        value = values.get(name, "")
        if "/ruta/" in value or "URL_DEL_" in value:
            errors.append(f"{name} conserva un placeholder; sustitúyalo")
    if values.get("ESTACION_ALLSKY_STATION_NAME") == "mi_estacion_allsky":
        errors.append("ESTACION_ALLSKY_STATION_NAME conserva el valor ficticio")
    try:
        ZoneInfo(values.get("ESTACION_ALLSKY_TIMEZONE", ""))
    except Exception:
        errors.append("ESTACION_ALLSKY_TIMEZONE no es una zona IANA válida")
    try:
        latitude = float(values.get("ESTACION_ALLSKY_LATITUDE", "nan"))
        if not -90 <= latitude <= 90:
            raise ValueError
    except ValueError:
        errors.append("latitud fuera de [-90, 90]")
    try:
        longitude = float(values.get("ESTACION_ALLSKY_LONGITUDE", "nan"))
        if not -180 <= longitude <= 180:
            raise ValueError
    except ValueError:
        errors.append("longitud fuera de [-180, 180]")
    if values.get("ESTACION_ALLSKY_LATITUDE") in {"0", "0.0"} and values.get(
        "ESTACION_ALLSKY_LONGITUDE"
    ) in {"0", "0.0"}:
        errors.append("sustituya las coordenadas ficticias 0.0, 0.0")
    try:
        interval = int(values.get("ESTACION_ALLSKY_ACQUISITION_INTERVAL_MINUTES", "0"))
        if interval <= 0 or 1440 % interval:
            raise ValueError
    except ValueError:
        errors.append("la cadencia debe ser un entero positivo que divida 1440")

    try:
        science_enabled = enabled(values, "ESTACION_ALLSKY_ENABLE_CLOUD_COVER") or enabled(
            values, "ESTACION_ALLSKY_ENABLE_BRIGHTNESS_MAP"
        ) or enabled(values, "ESTACION_ALLSKY_ENABLE_CLOUD_FREQUENCY")
        cloud_enabled = enabled(values, "ESTACION_ALLSKY_ENABLE_CLOUD_COVER")
        backup_enabled = enabled(values, "ESTACION_ALLSKY_ENABLE_GDRIVE_BACKUP")
        video_enabled = enabled(values, "ESTACION_ALLSKY_METEOR_VIDEO_ENABLED")
    except ValueError as error:
        errors.append(str(error))
        science_enabled = cloud_enabled = backup_enabled = video_enabled = False

    geometry_dir = Path(
        values.get(
            "ESTACION_ALLSKY_ACTIVE_GEOMETRY_DIR",
            str(ROOT / "calibracion" / "activa" / "geometria"),
        )
    ).expanduser()
    if science_enabled:
        try:
            if int(values.get("ESTACION_ALLSKY_SCIENCE_IMAGE_SIZE_PX", "0")) <= 0:
                raise ValueError
        except ValueError:
            errors.append("SCIENCE_IMAGE_SIZE_PX debe ser el lado real positivo de la imagen")
        for filename in ("calibration.json", "pixel_geometry.py"):
            if not (geometry_dir / filename).is_file():
                errors.append(f"producto científico activo sin {geometry_dir / filename}")
    if cloud_enabled:
        calibration_root = Path(values.get("ESTACION_ALLSKY_PROJECT_ROOT", ROOT)) / "calibracion" / "activa" / "nubes_rb_global_angular"
        required_cloud_files = (
            "manifest.json",
            "brillo/clear_brightness_reference.npy",
            "luna_angular/metadata.json",
            "canales_blur31/blue/clear_sky_base_without_moon.npy",
            "canales_blur31/green/clear_sky_base_without_moon.npy",
            "canales_blur31/red/clear_sky_base_without_moon.npy",
        )
        for relative in required_cloud_files:
            if not (calibration_root / relative).is_file():
                errors.append(f"cobertura nubosa activa sin {calibration_root / relative}")

    try:
        if enabled(values, "ESTACION_ALLSKY_ENABLE_FISHEYE_MASK") and int(
            values.get("ESTACION_ALLSKY_FISHEYE_MASK_RADIUS", "0")
        ) <= 0:
            errors.append("máscara fisheye activa sin radio medido")
    except ValueError:
        errors.append("FISHEYE_MASK_RADIUS debe ser un entero positivo")

    if not skip_hardware:
        commands = ["rpicam-still"]
        if video_enabled:
            commands.extend([values.get("ESTACION_ALLSKY_RPICAM_VID_COMMAND", "rpicam-vid"), "ffmpeg"])
        if backup_enabled:
            commands.append("rclone")
        for command in commands:
            if not shutil.which(command):
                errors.append(f"ejecutable no encontrado: {command}")
        optional_modules = []
        if enabled(values, "ESTACION_ALLSKY_ENABLE_BME280_EXTERNAL") or enabled(
            values, "ESTACION_ALLSKY_ENABLE_BME280_INTERNAL"
        ):
            optional_modules.extend(["bme280", "smbus2"])
        if enabled(values, "ESTACION_ALLSKY_ENABLE_TSL2591"):
            optional_modules.append("adafruit_tsl2591")
        if enabled(values, "ESTACION_ALLSKY_ENABLE_WIND") or enabled(
            values, "ESTACION_ALLSKY_ENABLE_ANEMOMETER"
        ):
            optional_modules.append("gpiozero")
        for module in optional_modules:
            if importlib.util.find_spec(module) is None:
                errors.append(f"módulo Python opcional no instalado: {module}")
    return errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--skip-hardware", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        values = read_env(args.config.expanduser().resolve())
        errors = validate(values, args.skip_hardware)
    except (OSError, ValueError) as error:
        errors = [str(error)]
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("Perfil válido. No se ha iniciado ni modificado ningún servicio.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
