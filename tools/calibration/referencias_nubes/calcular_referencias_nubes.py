"""Generar los modelos de referencia para el cálculo de nubes.

El programa crea dos resultados candidatos a partir de carpetas indicadas por
el usuario: la referencia R/B de cielo despejado y el modelo gris temporal de
la Luna. Ambos usan la geometría y la ubicación de ``calibration.json``.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import cv2
import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, get_body, get_sun
from astropy.time import Time
from astropy.utils import iers


# La calibración debe poder hacerse sin conexión a internet.
iers.conf.auto_download = False

PROCESS_SIZE = 1000
MOON_MODEL_RADIUS = 480
MOON_MIN_RADIUS = 260
MOON_FEATHER_PIXELS = 60
MOON_ILLUMINATION_EXPONENT = 0.75
TIMESTAMP_RE = re.compile(r"(?<!\d)(\d{8})_(\d{6})(?!\d)")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", type=Path, required=True, help="pixel_geometry.py validado")
    parser.add_argument("--clear-images", type=Path, required=True, help="carpeta de cielo despejado sin Luna")
    parser.add_argument("--moon-images", type=Path, required=True, help="carpeta de cielo despejado con Luna")
    parser.add_argument(
        "--calibration-json",
        type=Path,
        help="calibration.json; por defecto se busca junto a la geometría",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="carpeta candidata para la referencia R/B",
    )
    parser.add_argument(
        "--moon-output",
        type=Path,
        required=True,
        help="carpeta candidata para el modelo temporal gris de la Luna",
    )
    parser.add_argument("--overwrite", action="store_true", help="reemplazar las dos carpetas de salida")
    return parser.parse_args()


def image_paths(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*") if path.suffix.lower() in IMAGE_SUFFIXES)


def load_geometry(path: Path):
    spec = importlib.util.spec_from_file_location("reference_geometry", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No se pudo cargar la geometría: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "horizontal_to_pixel"):
        raise RuntimeError("La geometría no contiene horizontal_to_pixel().")
    return module


def load_station(calibration_path: Path) -> tuple[EarthLocation, ZoneInfo, dict]:
    if not calibration_path.is_file():
        raise FileNotFoundError(f"No existe calibration.json: {calibration_path}")
    metadata = json.loads(calibration_path.read_text(encoding="utf-8"))
    location = metadata.get("location", {})
    try:
        site = EarthLocation.from_geodetic(
            float(location["longitude_deg"]) * u.deg,
            float(location["latitude_deg"]) * u.deg,
            float(location.get("elevation_m", 0.0)) * u.m,
        )
        timezone = ZoneInfo(metadata["timezone"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("calibration.json debe incluir ubicación y zona horaria válidas.") from error
    return site, timezone, metadata


def timestamp_from_path(path: Path, timezone: ZoneInfo) -> datetime:
    match = TIMESTAMP_RE.search(path.name)
    if not match:
        raise ValueError("el nombre no contiene YYYYMMDD_HHMMSS")
    naive = datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")
    return naive.replace(tzinfo=timezone)


def moon_context(timestamp: datetime, site: EarthLocation) -> tuple[float, float, float]:
    observation_time = Time(timestamp)
    frame = AltAz(obstime=observation_time, location=site)
    moon = get_body("moon", observation_time, location=site).transform_to(frame)
    sun = get_sun(observation_time).transform_to(frame)
    fraction = 0.5 * (1.0 - np.cos(float(moon.separation(sun).rad)))
    return float(moon.az.deg), float(moon.alt.deg), float(np.clip(fraction, 0.0, 1.0))


def resize_image(path: Path) -> tuple[np.ndarray, tuple[int, int]] | None:
    # cv2.imread falla en Windows cuando la ruta contiene caracteres como «ó».
    # Leer los bytes directamente mantiene el programa utilizable dentro de
    # la carpeta Calibración sin imponer nombres ASCII al usuario.
    try:
        encoded = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        return None
    height, width = image.shape[:2]
    small = cv2.resize(image, (PROCESS_SIZE, PROCESS_SIZE), interpolation=cv2.INTER_AREA)
    return small.astype(np.float32), (width, height)


def load_clear_reference(paths: list[Path], source_folder: Path) -> tuple[np.ndarray, tuple[int, int]]:
    images, source_shape = [], None
    for path in paths:
        loaded = resize_image(path)
        if loaded is None:
            continue
        image, shape = loaded
        if source_shape is None:
            source_shape = shape
        if shape != source_shape:
            raise ValueError("Las fotos sin Luna no tienen todas el mismo tamaño.")
        images.append(image)
    if not images or source_shape is None:
        raise RuntimeError(f"No hay imágenes válidas en {source_folder}")
    return np.median(np.stack(images), axis=0), source_shape


def scientific_mask(geometry, source_shape: tuple[int, int]) -> np.ndarray:
    width, height = source_shape
    points = [geometry.horizontal_to_pixel(azimuth, 15) for azimuth in range(360)]
    full = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(full, [np.rint(points).astype(np.int32)], 255)
    return cv2.resize(full, (PROCESS_SIZE, PROCESS_SIZE), interpolation=cv2.INTER_NEAREST) > 0


def crop_centered(values: np.ndarray, center: tuple[int, int]) -> np.ndarray:
    radius = MOON_MODEL_RADIUS
    padded = cv2.copyMakeBorder(values, radius, radius, radius, radius, cv2.BORDER_CONSTANT)
    x, y = center
    return padded[y:y + 2 * radius + 1, x:x + 2 * radius + 1]


def phase_strength(fraction: float) -> float:
    return max(float(fraction), 0.0) ** MOON_ILLUMINATION_EXPONENT


def moon_patches(
    paths: list[Path],
    clear_base: np.ndarray,
    source_shape: tuple[int, int],
    geometry,
    site: EarthLocation,
    timezone: ZoneInfo,
    mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float, list[dict], list[dict]]:
    color_patches, gray_patches, diffuse_values = [], [], []
    accepted, rejected = [], []
    width, height = source_shape
    clear_gray = cv2.GaussianBlur(
        cv2.cvtColor(clear_base.astype(np.uint8), cv2.COLOR_BGR2GRAY), (11, 11), 0
    ).astype(np.float32)

    for path in paths:
        try:
            timestamp = timestamp_from_path(path, timezone)
            azimuth, altitude, fraction = moon_context(timestamp, site)
            if altitude <= 0.0:
                raise ValueError("la Luna estaba bajo el horizonte")
            strength = phase_strength(fraction)
            if strength < 0.03:
                raise ValueError("fracción iluminada demasiado baja")
            loaded = resize_image(path)
            if loaded is None:
                raise ValueError("no se pudo leer la imagen")
            image, shape = loaded
            if shape != source_shape:
                raise ValueError("tamaño de imagen distinto al de la referencia despejada")
            full_x, full_y = geometry.horizontal_to_pixel(azimuth, altitude)
            center = (
                int(round(full_x * PROCESS_SIZE / width)),
                int(round(full_y * PROCESS_SIZE / height)),
            )
            if not (0 <= center[0] < PROCESS_SIZE and 0 <= center[1] < PROCESS_SIZE):
                raise ValueError("la posición prevista de la Luna queda fuera de la imagen")

            residual = np.maximum(image - clear_base, 0.0) / strength
            gray = cv2.GaussianBlur(
                cv2.cvtColor(image.astype(np.uint8), cv2.COLOR_BGR2GRAY), (11, 11), 0
            ).astype(np.float32)
            gray_residual = np.maximum(gray - clear_gray, 0.0) / strength
            color_patches.append(crop_centered(residual, center))
            gray_patches.append(crop_centered(gray_residual, center))
            diffuse_values.append(float(np.median(gray_residual[mask])))
            accepted.append({
                "file": path.name,
                "timestamp": timestamp.isoformat(),
                "altitude_deg": round(altitude, 3),
                "azimuth_deg": round(azimuth, 3),
                "illuminated_fraction": round(fraction, 6),
            })
        except (OSError, ValueError) as error:
            rejected.append({"file": path.name, "reason": str(error)})

    if not color_patches:
        raise RuntimeError("No hay fotos con Luna válidas para crear el modelo lunar.")
    color_template = np.median(np.stack(color_patches), axis=0).astype(np.float32)
    gray_template = np.median(np.stack(gray_patches), axis=0).astype(np.float32)
    diffuse = float(np.median(diffuse_values))
    return color_template, gray_template, diffuse, accepted, rejected


def prepare_output(path: Path, overwrite: bool) -> None:
    if not path.exists():
        return
    if not overwrite:
        raise FileExistsError(f"Ya existe {path}; use --overwrite o elija otra salida.")
    shutil.rmtree(path)


def save_models(
    cloud_output: Path,
    moon_output: Path,
    clear_base: np.ndarray,
    color_template: np.ndarray,
    gray_template: np.ndarray,
    diffuse: float,
    accepted: list[dict],
    rejected: list[dict],
    calibration_metadata: dict,
) -> None:
    lunar = cloud_output / "luna_difusa"
    brightness = cloud_output / "brillo"
    colors = cloud_output / "canales_blur31"
    lunar.mkdir(parents=True)
    brightness.mkdir()
    colors.mkdir()
    clear_gray = cv2.GaussianBlur(
        cv2.cvtColor(clear_base.astype(np.uint8), cv2.COLOR_BGR2GRAY), (11, 11), 0
    )
    np.save(brightness / "clear_brightness_reference.npy", clear_gray)
    np.save(lunar / "moon_halo_template_phase_normalized.npy", gray_template)
    np.save(lunar / "moon_diffuse_global_phase_normalized.npy", np.asarray([diffuse], dtype=np.float32))
    for index, name in enumerate(("blue", "green", "red")):
        directory = colors / name
        directory.mkdir()
        np.save(
            directory / "clear_sky_base_without_moon.npy",
            cv2.GaussianBlur(clear_base[:, :, index].astype(np.uint8), (31, 31), 0),
        )
        np.save(directory / "moon_halo_template_phase_normalized.npy", color_template[:, :, index])

    manifest = {
        "process_size": PROCESS_SIZE,
        "source_images_used": len(accepted),
        "source_images_rejected": len(rejected),
        "moon_illumination_exponent": MOON_ILLUMINATION_EXPONENT,
        "accepted_images": accepted,
        "rejected_images": rejected,
    }
    (cloud_output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    moon_output.mkdir(parents=True)
    np.save(moon_output / "moon_halo_model.npy", gray_template)
    moon_metadata = {
        "process_size": PROCESS_SIZE,
        "model_radius_px": MOON_MODEL_RADIUS,
        "minimum_radius_px": MOON_MIN_RADIUS,
        "feather_pixels": MOON_FEATHER_PIXELS,
        "illumination_exponent": MOON_ILLUMINATION_EXPONENT,
        "phase_normalized": True,
        "source_images_used": len(accepted),
        "source_images_rejected": len(rejected),
        "geometry_night_date": calibration_metadata.get("night_date"),
    }
    (moon_output / "moon_halo_model.json").write_text(
        json.dumps(moon_metadata, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def main() -> int:
    args = parse_args()
    if args.output.resolve() == args.moon_output.resolve():
        raise ValueError("--output y --moon-output deben ser carpetas distintas.")
    geometry = load_geometry(args.geometry)
    calibration_path = args.calibration_json or args.geometry.with_name("calibration.json")
    site, timezone, calibration_metadata = load_station(calibration_path)
    clear_paths = image_paths(args.clear_images)
    moon_paths = image_paths(args.moon_images)
    if not clear_paths or not moon_paths:
        raise RuntimeError("Se necesitan fotos en Imagenes_despejado_sin_luna y Imagenes_despejado_con_luna.")
    clear_base, source_shape = load_clear_reference(clear_paths, args.clear_images)
    mask = scientific_mask(geometry, source_shape)
    color_template, gray_template, diffuse, accepted, rejected = moon_patches(
        moon_paths, clear_base, source_shape, geometry, site, timezone, mask
    )
    prepare_output(args.output, args.overwrite)
    prepare_output(args.moon_output, args.overwrite)
    save_models(
        args.output,
        args.moon_output,
        clear_base,
        color_template,
        gray_template,
        diffuse,
        accepted,
        rejected,
        calibration_metadata,
    )
    print(f"Referencia R/B candidata: {args.output}")
    print(f"Modelo lunar temporal candidato: {args.moon_output}")
    print(f"Fotos con Luna usadas: {len(accepted)}; descartadas: {len(rejected)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
