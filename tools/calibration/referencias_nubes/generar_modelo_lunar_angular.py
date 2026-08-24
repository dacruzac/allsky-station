"""Construir un modelo lunar de cielo despejado en coordenadas angulares.

La versión inicial del modelo alineaba parches circulares de un radio fijo en
píxeles. Eso no es coherente con la proyección ojo de pez: el mismo ángulo
celeste ocupa un número de píxeles distinto según la posición de la Luna.

Este generador usa las efemérides extraídas del nombre de cada imagen y la
geometría calibrada para convertir cada píxel a (azimut, altura). El resultado
es un perfil de brillo respecto a la separación angular real de la Luna, con
una amplitud ajustada empíricamente en función de fase y altura lunar.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import cv2
import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, get_body, get_sun
from astropy.time import Time
from astropy.utils import iers


# La calibración debe poder repetirse sin red en el PC y en la Raspi.
iers.conf.auto_download = False
iers.conf.iers_degraded_accuracy = "warn"

# La referencia base sin Luna ya fue validada con el método final. El ajuste
# actual solo debe sustituir el término lunar; regenerar ese fondo cambiaría
# innecesariamente el comportamiento de las noches sin Luna.
PROCESS_SIZE = 1000
MIN_ALTITUDE_DEG = 15.0
ANGULAR_BIN_DEG = 0.5
MAX_SEPARATION_DEG = 150.0
PROFILE_REFERENCE_MIN_DEG = 8.0
PROFILE_REFERENCE_MAX_DEG = 70.0
# La forma del halo no es idéntica con Luna baja iluminada y casi llena. Las
# dos anclas se extraen de las fuentes reales y se interpolan entre fases.
LOW_PHASE_ANCHOR = 0.55
HIGH_PHASE_ANCHOR = 0.93
# La extensión y la asimetría del halo cambian con la altura lunar. Se usan
# dos anclas físicas y selecciones algo más anchas para que cada una reúna
# varias noches independientes.
LOW_ALTITUDE_ANCHOR_DEG = 15.0
HIGH_ALTITUDE_ANCHOR_DEG = 55.0
LOW_ALTITUDE_SELECTION_MAX_DEG = 25.0
HIGH_ALTITUDE_SELECTION_MIN_DEG = 45.0
# Para estimar la asimetría se comparan sectores orientados hacia el cénit y
# hacia el horizonte. El coseno evita mezclar los sectores transversales.
DIRECTION_SECTOR_COSINE_MIN = 0.35
# Cerca del cénit la dirección radial "hacia el cénit" deja de estar bien
# condicionada y pequeños errores de posición hacen girar la asimetría. Se
# conserva el perfil radial aprendido con altura, pero la componente
# direccional se desvanece suavemente antes de llegar al cénit.
DIRECTION_FADE_START_ALTITUDE_DEG = 50.0
DIRECTION_ZERO_ALTITUDE_DEG = 75.0
# Las referencias históricas muestran que el perfil radial simple ya funciona
# bien con poca Luna. La corrección de forma se introduce progresivamente al
# crecer la iluminación, que es donde aparece el desajuste observado.
SHAPE_EFFECT_PHASE_START = 0.55
SHAPE_EFFECT_PHASE_FULL = 0.80
# Solo una noche alcanza alturas superiores a 60 grados. Para no extrapolar
# agresivamente una forma aprendida sobre todo entre 45 y 60 grados, el ajuste
# de forma se regulariza hacia el perfil radial base al aproximarse al cénit.
# La amplitud física por altura sigue activa en todo momento.
SHAPE_FADE_START_ALTITUDE_DEG = 55.0
SHAPE_ZERO_ALTITUDE_DEG = 60.0
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
TIMESTAMP_RE = re.compile(r"(?<!\d)(\d{8})_(\d{6})(?!\d)")
CHANNEL_NAMES = ("gray", "blue", "green", "red")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", type=Path, required=True, help="pixel_geometry.py validado")
    parser.add_argument("--clear-images", type=Path, required=True, help="carpeta de cielo despejado sin Luna")
    parser.add_argument("--moon-images", type=Path, required=True, help="carpeta de cielo despejado con Luna")
    parser.add_argument("--base-reference", type=Path, required=True, help="referencia base validada generada previamente")
    parser.add_argument(
        "--calibration-json",
        type=Path,
        help="calibration.json; por defecto se busca junto a la geometría",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="carpeta candidata de referencia de brillo, color y Luna angular",
    )
    parser.add_argument(
        "--moon-output",
        type=Path,
        required=True,
        help="carpeta candidata compacta del modelo angular gris",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="reemplazar las carpetas de salida ya existentes",
    )
    return parser.parse_args()


def image_paths(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*") if path.suffix.lower() in IMAGE_SUFFIXES)


def load_geometry(path: Path):
    spec = importlib.util.spec_from_file_location("angular_moon_geometry", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No se pudo cargar la geometría: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    required = ("horizontal_to_pixel", "R_WORLD_TO_CAMERA", "CX", "CY", "SCALE")
    missing = [name for name in required if not hasattr(module, name)]
    if missing:
        raise RuntimeError(f"La geometría no contiene: {', '.join(missing)}")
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
    return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S").replace(tzinfo=timezone)


def moon_context(timestamp: datetime, site: EarthLocation) -> tuple[float, float, float]:
    observation_time = Time(timestamp)
    frame = AltAz(obstime=observation_time, location=site)
    moon = get_body("moon", observation_time, location=site).transform_to(frame)
    sun = get_sun(observation_time).transform_to(frame)
    fraction = 0.5 * (1.0 - np.cos(float(moon.separation(sun).rad)))
    return float(moon.az.deg), float(moon.alt.deg), float(np.clip(fraction, 0.0, 1.0))


def read_resized(path: Path) -> tuple[np.ndarray, tuple[int, int]] | None:
    """Leer de forma segura también en rutas de Windows con acentos."""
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


def clear_source_shape(paths: list[Path], source_folder: Path) -> tuple[tuple[int, int], list[str]]:
    accepted: list[str] = []
    source_shape: tuple[int, int] | None = None
    for path in paths:
        loaded = read_resized(path)
        if loaded is None:
            continue
        image, shape = loaded
        if source_shape is None:
            source_shape = shape
        if shape != source_shape:
            raise ValueError("Las imágenes sin Luna no tienen todas el mismo tamaño.")
        accepted.append(path.name)
    if not accepted or source_shape is None:
        raise RuntimeError(f"No hay imágenes despejadas válidas en {source_folder}")
    return source_shape, accepted


def load_validated_base_channels(reference_root: Path) -> dict[str, np.ndarray]:
    """Cargar exactamente el fondo sin Luna usado por el detector aprobado."""
    gray_path = reference_root / "brillo" / "clear_brightness_reference.npy"
    if not gray_path.is_file():
        raise FileNotFoundError(f"No existe la referencia gris validada: {gray_path}")
    result = {"gray": np.load(gray_path).astype(np.uint8)}
    for name in ("blue", "green", "red"):
        path = reference_root / "canales_blur31" / name / "clear_sky_base_without_moon.npy"
        if not path.is_file():
            raise FileNotFoundError(f"No existe la referencia {name} validada: {path}")
        result[name] = np.load(path).astype(np.uint8)
    for name, image in result.items():
        if image.shape != (PROCESS_SIZE, PROCESS_SIZE):
            raise ValueError(f"La referencia validada {name} tiene forma {image.shape}")
    return result


def scientific_mask(geometry, source_shape: tuple[int, int]) -> np.ndarray:
    width, height = source_shape
    points = [geometry.horizontal_to_pixel(azimuth, MIN_ALTITUDE_DEG) for azimuth in range(360)]
    full = np.zeros((height, width), dtype=np.uint8)
    cv2.fillPoly(full, [np.rint(points).astype(np.int32)], 255)
    return cv2.resize(full, (PROCESS_SIZE, PROCESS_SIZE), interpolation=cv2.INTER_NEAREST) > 0


def pixel_to_horizontal_grid(geometry, source_shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Inversa vectorizada de la proyección calibrada para 1000×1000 píxeles."""
    width, height = source_shape
    if width != height:
        raise ValueError("Las imágenes científicas deben ser cuadradas tras el recorte fisheye")
    scale_to_original = float(width) / PROCESS_SIZE
    coordinates = (np.arange(PROCESS_SIZE, dtype=np.float64) + 0.5) * scale_to_original
    x_grid, y_grid = np.meshgrid(coordinates, coordinates)
    dx = x_grid - float(geometry.CX)
    parity = -1.0 if getattr(geometry, "MIRRORED", False) else 1.0
    dy = (y_grid - float(geometry.CY)) * parity
    radius = np.hypot(dx, dy)
    scale = float(geometry.SCALE)
    projection = getattr(geometry, "MODEL", "polynomial")

    if projection == "equidistant":
        theta = radius / scale
    elif projection == "equisolid":
        theta = 2.0 * np.arcsin(np.clip(radius / (2.0 * scale), 0.0, 1.0))
    elif projection == "stereographic":
        theta = 2.0 * np.arctan(radius / (2.0 * scale))
    elif projection == "orthographic":
        theta = np.arcsin(np.clip(radius / scale, 0.0, 1.0))
    else:
        k3 = float(getattr(geometry, "K3", 0.0))
        theta = radius / scale
        for _ in range(10):
            radial_value = scale * (theta + k3 * theta**3)
            radial_derivative = scale * (1.0 + 3.0 * k3 * theta**2)
            theta -= (radial_value - radius) / np.maximum(radial_derivative, 1e-12)

    safe_radius = np.maximum(radius, 1e-12)
    q_x = np.sin(theta) * dx / safe_radius
    q_y = np.sin(theta) * dy / safe_radius
    q_z = np.cos(theta)
    q_x[radius < 1e-12] = 0.0
    q_y[radius < 1e-12] = 0.0
    rotation = np.asarray(geometry.R_WORLD_TO_CAMERA, dtype=np.float64)
    world_x = rotation[0, 0] * q_x + rotation[1, 0] * q_y + rotation[2, 0] * q_z
    world_y = rotation[0, 1] * q_x + rotation[1, 1] * q_y + rotation[2, 1] * q_z
    world_z = rotation[0, 2] * q_x + rotation[1, 2] * q_y + rotation[2, 2] * q_z
    azimuth = np.degrees(np.arctan2(world_x, world_y)) % 360.0
    altitude = np.degrees(np.arcsin(np.clip(world_z, -1.0, 1.0)))
    return azimuth.astype(np.float32), altitude.astype(np.float32)


def angular_separation_grid(
    azimuth_grid: np.ndarray,
    altitude_grid: np.ndarray,
    moon_azimuth_deg: float,
    moon_altitude_deg: float,
) -> np.ndarray:
    azimuth = np.radians(azimuth_grid)
    altitude = np.radians(altitude_grid)
    moon_azimuth = math.radians(moon_azimuth_deg)
    moon_altitude = math.radians(moon_altitude_deg)
    cosine = (
        np.sin(altitude) * math.sin(moon_altitude)
        + np.cos(altitude) * math.cos(moon_altitude) * np.cos(azimuth - moon_azimuth)
    )
    return np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))).astype(np.float32)


def radial_edges() -> np.ndarray:
    return np.arange(0.0, MAX_SEPARATION_DEG + ANGULAR_BIN_DEG * 1.01, ANGULAR_BIN_DEG)


def radial_profiles(
    values_by_channel: dict[str, np.ndarray],
    separation_deg: np.ndarray,
    valid: np.ndarray,
    edges: np.ndarray,
) -> dict[str, np.ndarray]:
    """Mediana robusta por anillo, ordenando la geometría una sola vez.

    Hacer una máscara de 1000×1000 para cada anillo y para cada canal supone
    miles de millones de comparaciones. Agrupar los píxeles por su índice de
    anillo mantiene exactamente la misma estadística y hace viable procesar
    todas las referencias de luna llena.
    """
    count = len(edges) - 1
    indices = np.floor(separation_deg[valid] / ANGULAR_BIN_DEG).astype(np.int32)
    inside = (indices >= 0) & (indices < count)
    indices = indices[inside]
    order = np.argsort(indices, kind="stable")
    ordered_indices = indices[order]
    starts = np.searchsorted(ordered_indices, np.arange(count), side="left")
    ends = np.searchsorted(ordered_indices, np.arange(count), side="right")
    output: dict[str, np.ndarray] = {}
    for name, values in values_by_channel.items():
        ordered_values = values[valid][inside][order]
        profile = np.full(count, np.nan, dtype=np.float32)
        for index, (start, end) in enumerate(zip(starts, ends)):
            if end - start >= 24:
                profile[index] = float(np.median(ordered_values[start:end]))
        output[name] = profile
    return output


def fill_and_smooth_profile(profile: np.ndarray) -> np.ndarray:
    positions = np.arange(profile.size)
    finite = np.isfinite(profile)
    if np.count_nonzero(finite) < 3:
        raise RuntimeError("Perfil angular incompleto: no hay suficientes anillos válidos")
    result = np.interp(positions, positions[finite], profile[finite]).astype(np.float32)
    # El suavizado es corto (1°): elimina ruido de anillos sin borrar el núcleo lunar.
    result = cv2.GaussianBlur(result.reshape(1, -1), (0, 0), 1.2).reshape(-1)
    return np.clip(result, 0.0, None).astype(np.float32)


def fill_and_smooth_signed_profile(profile: np.ndarray) -> np.ndarray:
    """Interpolar y suavizar un perfil que puede tener ambos signos."""
    positions = np.arange(profile.size)
    finite = np.isfinite(profile)
    if np.count_nonzero(finite) < 3:
        raise RuntimeError("Perfil direccional incompleto")
    result = np.interp(positions, positions[finite], profile[finite]).astype(np.float32)
    result = cv2.GaussianBlur(result.reshape(1, -1), (0, 0), 2.2).reshape(-1)
    return np.clip(result, -0.75, 0.75).astype(np.float32)


def profile_amplitude(profile: np.ndarray, edges: np.ndarray) -> float:
    centers = (edges[:-1] + edges[1:]) / 2.0
    region = (centers >= PROFILE_REFERENCE_MIN_DEG) & (centers <= PROFILE_REFERENCE_MAX_DEG)
    values = profile[region & np.isfinite(profile)]
    if values.size == 0:
        return float("nan")
    return float(np.median(values))


def robust_linear_fit(features: np.ndarray, target: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Ajuste log-lineal con rechazo iterativo de puntos claramente atípicos."""
    keep = np.isfinite(target) & np.all(np.isfinite(features), axis=1) & (weights > 0.0)
    if np.count_nonzero(keep) < features.shape[1] + 2:
        raise RuntimeError("No hay suficientes fuentes para ajustar fase y altura lunar")
    for _ in range(8):
        root_weights = np.sqrt(weights[keep])[:, None]
        coefficients, *_ = np.linalg.lstsq(features[keep] * root_weights, target[keep] * root_weights[:, 0], rcond=None)
        residual = target - features @ coefficients
        core = residual[keep]
        median = float(np.median(core))
        mad = float(np.median(np.abs(core - median)))
        if mad < 1e-6:
            break
        updated = keep & (np.abs(residual - median) <= 3.5 * 1.4826 * mad)
        if np.array_equal(updated, keep) or np.count_nonzero(updated) < features.shape[1] + 2:
            break
        keep = updated
    return coefficients.astype(np.float32), keep


def profile_for_phase(
    low_profile: np.ndarray,
    high_profile: np.ndarray,
    illuminated_fraction: float,
) -> np.ndarray:
    blend = np.clip(
        (float(illuminated_fraction) - LOW_PHASE_ANCHOR)
        / (HIGH_PHASE_ANCHOR - LOW_PHASE_ANCHOR),
        0.0,
        1.0,
    )
    return ((1.0 - blend) * low_profile + blend * high_profile).astype(np.float32)


def profile_for_altitude(
    low_profile: np.ndarray,
    high_profile: np.ndarray,
    moon_altitude_deg: float,
) -> np.ndarray:
    blend = np.clip(
        (float(moon_altitude_deg) - LOW_ALTITUDE_ANCHOR_DEG)
        / (HIGH_ALTITUDE_ANCHOR_DEG - LOW_ALTITUDE_ANCHOR_DEG),
        0.0,
        1.0,
    )
    return ((1.0 - blend) * low_profile + blend * high_profile).astype(np.float32)


def moon_direction_cosine_grid(
    separation_deg: np.ndarray,
    altitude_grid: np.ndarray,
    moon_altitude_deg: float,
) -> np.ndarray:
    """Coseno de la dirección Luna→píxel respecto a Luna→cénit.

    +1 apunta hacia el cénit, -1 hacia el horizonte y 0 es transversal. La
    definición es esférica, por lo que sigue siendo válida en todo el ojo de
    pez y no depende de la escala local en píxeles.
    """
    separation = np.radians(separation_deg.astype(np.float64))
    moon_altitude = math.radians(float(moon_altitude_deg))
    pixel_altitude = np.radians(altitude_grid.astype(np.float64))
    denominator = math.cos(moon_altitude) * np.sin(separation)
    numerator = np.sin(pixel_altitude) - math.sin(moon_altitude) * np.cos(separation)
    result = np.zeros_like(separation, dtype=np.float64)
    np.divide(numerator, denominator, out=result, where=np.abs(denominator) > 1e-6)
    return np.clip(result, -1.0, 1.0).astype(np.float32)


def render_model(
    base: np.ndarray,
    profile: np.ndarray,
    phase_profiles: tuple[np.ndarray, np.ndarray] | None,
    altitude_corrections: tuple[np.ndarray, np.ndarray] | None,
    directional_profiles: tuple[np.ndarray, np.ndarray] | None,
    coefficients: np.ndarray,
    moon_azimuth_deg: float,
    moon_altitude_deg: float,
    illuminated_fraction: float,
    azimuth_grid: np.ndarray,
    altitude_grid: np.ndarray,
    scientific: np.ndarray,
    centers_deg: np.ndarray,
) -> np.ndarray:
    if moon_altitude_deg <= 0.0:
        result = base.copy()
        result[~scientific] = 0.0
        return result
    phase = max(float(illuminated_fraction), 0.01)
    altitude_factor = max(math.sin(math.radians(moon_altitude_deg)), 0.08)
    strength = math.exp(float(coefficients[0])) * phase ** float(coefficients[1]) * altitude_factor ** float(coefficients[2])
    separation = angular_separation_grid(azimuth_grid, altitude_grid, moon_azimuth_deg, moon_altitude_deg)
    if phase_profiles is not None:
        profile = profile_for_phase(
            phase_profiles[0], phase_profiles[1], illuminated_fraction
        )
    if altitude_corrections is not None:
        shape_effect = np.clip(
            (float(illuminated_fraction) - SHAPE_EFFECT_PHASE_START)
            / (SHAPE_EFFECT_PHASE_FULL - SHAPE_EFFECT_PHASE_START),
            0.0,
            1.0,
        )
        shape_altitude_effect = np.clip(
            (SHAPE_ZERO_ALTITUDE_DEG - float(moon_altitude_deg))
            / (SHAPE_ZERO_ALTITUDE_DEG - SHAPE_FADE_START_ALTITUDE_DEG),
            0.0,
            1.0,
        )
        shape_effect *= shape_altitude_effect
        altitude_correction = profile_for_altitude(
            altitude_corrections[0], altitude_corrections[1], moon_altitude_deg
        )
        profile = profile * (1.0 + shape_effect * (altitude_correction - 1.0))
    else:
        shape_effect = 0.0
    local = np.interp(separation, centers_deg, profile, left=float(profile[0]), right=0.0)
    if directional_profiles is not None:
        anisotropy_profile = profile_for_altitude(
            directional_profiles[0], directional_profiles[1], moon_altitude_deg
        )
        anisotropy = np.interp(
            separation, centers_deg, anisotropy_profile,
            left=float(anisotropy_profile[0]), right=0.0,
        )
        direction_cosine = moon_direction_cosine_grid(
            separation, altitude_grid, moon_altitude_deg
        )
        direction_altitude_effect = np.clip(
            (DIRECTION_ZERO_ALTITUDE_DEG - float(moon_altitude_deg))
            / (DIRECTION_ZERO_ALTITUDE_DEG - DIRECTION_FADE_START_ALTITUDE_DEG),
            0.0,
            1.0,
        )
        local *= np.clip(
            1.0
            + shape_effect
            * direction_altitude_effect
            * anisotropy
            * direction_cosine,
            0.2,
            2.0,
        )
    result = base.astype(np.float32) + local.astype(np.float32) * strength
    result[~scientific] = 0.0
    return np.clip(result, 0.0, 255.0).astype(np.float32)


def prepare_output(path: Path, overwrite: bool) -> None:
    if not path.exists():
        return
    if not overwrite:
        raise FileExistsError(f"Ya existe {path}; use --overwrite o indique una carpeta nueva")
    shutil.rmtree(path)


def channel_images(image: np.ndarray, gray_kernel: int = 11, color_kernel: int = 31) -> dict[str, np.ndarray]:
    gray = cv2.GaussianBlur(
        cv2.cvtColor(image.astype(np.uint8), cv2.COLOR_BGR2GRAY), (gray_kernel, gray_kernel), 0
    ).astype(np.float32)
    color = cv2.GaussianBlur(image.astype(np.uint8), (color_kernel, color_kernel), 0).astype(np.float32)
    blue, green, red = cv2.split(color)
    return {"gray": gray, "blue": blue, "green": green, "red": red}


def write_image(path: Path, image: np.ndarray) -> None:
    """Guardar una imagen incluso si la ruta de Windows contiene acentos."""
    success, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not success:
        raise RuntimeError(f"No se pudo codificar la imagen: {path}")
    encoded.tofile(str(path))


def write_diagnostics(
    output: Path,
    records: list[dict],
    bases: dict[str, np.ndarray],
    profiles: dict[str, np.ndarray],
    phase_profiles: dict[str, tuple[np.ndarray, np.ndarray]],
    altitude_corrections: dict[str, tuple[np.ndarray, np.ndarray]],
    directional_profiles: dict[str, tuple[np.ndarray, np.ndarray]],
    coefficients: dict[str, np.ndarray],
    azimuth_grid: np.ndarray,
    altitude_grid: np.ndarray,
    scientific: np.ndarray,
    centers_deg: np.ndarray,
) -> None:
    diagnostics = output / "diagnosticos"
    diagnostics.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for record in records:
        expected = render_model(
            bases["gray"], profiles["gray"], phase_profiles["gray"],
            altitude_corrections["gray"], directional_profiles["gray"], coefficients["gray"],
            record["azimuth_deg"], record["altitude_deg"], record["illuminated_fraction"],
            azimuth_grid, altitude_grid, scientific, centers_deg,
        )
        residual = record["channels"]["gray"] - expected
        residual[~scientific] = 0.0
        valid_values = residual[scientific]
        rows.append({
            "file": record["file"],
            "timestamp": record["timestamp"],
            "moon_altitude_deg": f"{record['altitude_deg']:.3f}",
            "moon_azimuth_deg": f"{record['azimuth_deg']:.3f}",
            "moon_illuminated_fraction_pct": f"{record['illuminated_fraction'] * 100:.3f}",
            "residual_median": f"{np.median(valid_values):.3f}",
            "residual_p90": f"{np.percentile(valid_values, 90):.3f}",
            "residual_rms": f"{np.sqrt(np.mean(valid_values**2)):.3f}",
        })
        observed = np.clip(record["channels"]["gray"], 0, 255).astype(np.uint8)
        expected_u8 = np.clip(expected, 0, 255).astype(np.uint8)
        signed = np.zeros((PROCESS_SIZE, PROCESS_SIZE, 3), dtype=np.uint8)
        signed[:, :, 2] = np.clip(residual, 0, 60).astype(np.uint8) * 4
        signed[:, :, 0] = np.clip(-residual, 0, 60).astype(np.uint8) * 4
        signed[~scientific] = 0
        panel = cv2.hconcat([
            cv2.cvtColor(observed, cv2.COLOR_GRAY2BGR),
            cv2.cvtColor(expected_u8, cv2.COLOR_GRAY2BGR),
            signed,
        ])
        for x, label in ((10, "Observado"), (PROCESS_SIZE + 10, "Modelo angular"), (PROCESS_SIZE * 2 + 10, "Residual: rojo +, azul -")):
            cv2.rectangle(panel, (x - 4, 4), (x + 400, 38), (0, 0, 0), -1)
            cv2.putText(panel, label, (x, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 1, cv2.LINE_AA)
        write_image(diagnostics / f"{Path(record['file']).stem}_modelo_angular.jpg", panel)
    fields = list(rows[0]) if rows else []
    with (diagnostics / "resumen_residuales.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    args = parse_args()
    if args.output.resolve() == args.moon_output.resolve():
        raise ValueError("--output y --moon-output deben ser carpetas distintas")
    geometry = load_geometry(args.geometry)
    calibration_path = args.calibration_json or args.geometry.with_name("calibration.json")
    site, timezone, calibration_metadata = load_station(calibration_path)
    clear_paths = image_paths(args.clear_images)
    moon_paths = image_paths(args.moon_images)
    if not clear_paths or not moon_paths:
        raise RuntimeError("Se necesitan fotos en Imagenes_despejado_sin_luna y Imagenes_despejado_con_luna")

    source_shape, clear_used = clear_source_shape(clear_paths, args.clear_images)
    scientific = scientific_mask(geometry, source_shape)
    azimuth_grid, altitude_grid = pixel_to_horizontal_grid(geometry, source_shape)
    edges = radial_edges()
    centers = (edges[:-1] + edges[1:]) / 2.0
    base_channels = load_validated_base_channels(args.base_reference)

    records: list[dict] = []
    rejected: list[dict] = []
    for path in moon_paths:
        try:
            timestamp = timestamp_from_path(path, timezone)
            azimuth, altitude, fraction = moon_context(timestamp, site)
            if altitude <= 0.0:
                raise ValueError("la Luna estaba bajo el horizonte")
            loaded = read_resized(path)
            if loaded is None:
                raise ValueError("no se pudo leer")
            image, shape = loaded
            if shape != source_shape:
                raise ValueError("tamaño de imagen distinto al de la referencia")
            separation = angular_separation_grid(azimuth_grid, altitude_grid, azimuth, altitude)
            channels = channel_images(image)
            residuals = {name: channels[name] - base_channels[name] for name in CHANNEL_NAMES}
            profiles = radial_profiles(residuals, separation, scientific, edges)
            direction_cosine = moon_direction_cosine_grid(separation, altitude_grid, altitude)
            zenith_profiles = radial_profiles(
                residuals,
                separation,
                scientific & (direction_cosine >= DIRECTION_SECTOR_COSINE_MIN),
                edges,
            )
            horizon_profiles = radial_profiles(
                residuals,
                separation,
                scientific & (direction_cosine <= -DIRECTION_SECTOR_COSINE_MIN),
                edges,
            )
            if not np.isfinite(profile_amplitude(profiles["gray"], edges)):
                raise ValueError("sin señal suficiente en los anillos angulares")
            records.append({
                "file": path.name,
                "timestamp": timestamp.isoformat(),
                "night": timestamp.strftime("%Y%m%d"),
                "azimuth_deg": azimuth,
                "altitude_deg": altitude,
                "illuminated_fraction": fraction,
                "channels": channels,
                "profiles": profiles,
                "zenith_profiles": zenith_profiles,
                "horizon_profiles": horizon_profiles,
            })
        except (OSError, ValueError) as error:
            rejected.append({"file": path.name, "reason": str(error)})
    if len(records) < 8:
        raise RuntimeError("No hay suficientes fotos lunares válidas para generar el modelo")

    # Cada noche tiene el mismo peso global: una ráfaga de muchas fotos no debe
    # dominar el ajuste frente a una noche de una fase lunar distinta.
    night_counts = Counter(record["night"] for record in records)
    weights = np.asarray([1.0 / night_counts[record["night"]] for record in records], dtype=np.float64)
    phase_values = np.asarray([max(record["illuminated_fraction"], 0.01) for record in records], dtype=np.float64)
    altitude_values = np.asarray([
        max(math.sin(math.radians(record["altitude_deg"])), 0.08) for record in records
    ], dtype=np.float64)
    features = np.column_stack([np.ones(len(records)), np.log(phase_values), np.log(altitude_values)])

    final_profiles: dict[str, np.ndarray] = {}
    coefficients: dict[str, np.ndarray] = {}
    source_amplitudes: dict[str, np.ndarray] = {}
    source_kept: dict[str, np.ndarray] = {}
    curves_by_channel: dict[str, np.ndarray] = {}
    for name in CHANNEL_NAMES:
        curves = np.stack([record["profiles"][name] for record in records]).astype(np.float32)
        curves_by_channel[name] = curves
        raw_amplitudes = np.asarray([profile_amplitude(curve, edges) for curve in curves], dtype=np.float32)
        if np.count_nonzero(np.isfinite(raw_amplitudes) & (raw_amplitudes > 0.05)) < 8:
            raise RuntimeError(f"El canal {name} no tiene señal lunar suficiente")
        normalized = curves / np.maximum(raw_amplitudes[:, None], 0.05)
        shape = fill_and_smooth_profile(np.nanmedian(normalized, axis=0))
        reference_region = (centers >= PROFILE_REFERENCE_MIN_DEG) & (centers <= PROFILE_REFERENCE_MAX_DEG)
        shape /= max(float(np.median(shape[reference_region])), 1e-4)
        amplitudes = np.asarray([
            float(np.median(curve[(shape > 0.03) & reference_region] / shape[(shape > 0.03) & reference_region]))
            for curve in curves
        ], dtype=np.float64)
        target = np.log(np.maximum(amplitudes, 0.05))
        fit, kept = robust_linear_fit(features, target, weights)
        predicted = np.exp(features @ fit)
        normalized = curves / np.maximum(predicted[:, None], 0.05)
        shape = fill_and_smooth_profile(np.nanmedian(normalized[kept], axis=0))
        # La escala del perfil se absorbe de nuevo en el ajuste final, dejando
        # que el modelo conserve unidades de intensidad de la cámara.
        amplitude_again = np.asarray([
            float(np.median(curve[(shape > 0.03) & reference_region] / shape[(shape > 0.03) & reference_region]))
            for curve in curves
        ], dtype=np.float64)
        fit, kept = robust_linear_fit(features, np.log(np.maximum(amplitude_again, 0.05)), weights)
        final_profiles[name] = shape.astype(np.float32)
        coefficients[name] = fit.astype(np.float32)
        source_amplitudes[name] = amplitude_again.astype(np.float32)
        source_kept[name] = kept

    # Se construyen dos perfiles angulares independientes. En vez de ampliar
    # un círculo de píxeles al crecer la fase, la forma del halo se interpola
    # entre la Luna poco iluminada y la Luna casi llena directamente en grados.
    phase_profiles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for name in CHANNEL_NAMES:
        curves = curves_by_channel[name]
        amplitudes = np.maximum(source_amplitudes[name], 0.05)
        normalized = curves / amplitudes[:, None]
        profiles_for_anchor = []
        for label, selection in (
            ("low", phase_values <= LOW_PHASE_ANCHOR),
            ("high", phase_values >= HIGH_PHASE_ANCHOR),
        ):
            nightly_profiles = []
            for night in sorted(night_counts):
                indices = np.asarray([
                    index for index, record in enumerate(records)
                    if record["night"] == night and selection[index]
                ])
                if indices.size:
                    nightly_profiles.append(np.nanmedian(normalized[indices], axis=0))
            if len(nightly_profiles) < 2:
                raise RuntimeError(f"No hay noches suficientes para el perfil {label} del canal {name}")
            profile = fill_and_smooth_profile(np.nanmedian(np.stack(nightly_profiles), axis=0))
            profile /= max(float(np.median(profile[reference_region])), 1e-4)
            profiles_for_anchor.append(profile.astype(np.float32))
        phase_profiles[name] = (profiles_for_anchor[0], profiles_for_anchor[1])

        # La amplitud se vuelve a ajustar usando la forma interpolada por fase,
        # de modo que intensidad y extensión angular no se confundan entre sí.
        phase_shapes = np.stack([
            profile_for_phase(profiles_for_anchor[0], profiles_for_anchor[1], fraction)
            for fraction in phase_values
        ])
        amplitudes = np.asarray([
            float(np.median(curve[(shape > 0.03) & reference_region] / shape[(shape > 0.03) & reference_region]))
            for curve, shape in zip(curves, phase_shapes)
        ], dtype=np.float64)
        fit, kept = robust_linear_fit(features, np.log(np.maximum(amplitudes, 0.05)), weights)
        coefficients[name] = fit.astype(np.float32)
        source_amplitudes[name] = amplitudes.astype(np.float32)
        source_kept[name] = kept

    # La fase controla el perfil radial principal. Después de retirarla junto
    # con la amplitud, el residuo sistemático que queda en cada anillo permite
    # aprender cuánto se ensancha o se concentra el halo con la altura lunar.
    altitude_corrections: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    altitude_selections = (
        np.asarray([
            record["altitude_deg"] <= LOW_ALTITUDE_SELECTION_MAX_DEG for record in records
        ], dtype=bool),
        np.asarray([
            record["altitude_deg"] >= HIGH_ALTITUDE_SELECTION_MIN_DEG for record in records
        ], dtype=bool),
    )
    for name in CHANNEL_NAMES:
        curves = curves_by_channel[name]
        phase_shapes = np.stack([
            profile_for_phase(
                phase_profiles[name][0], phase_profiles[name][1], fraction
            )
            for fraction in phase_values
        ])
        denominator = np.maximum(source_amplitudes[name][:, None], 0.05) * phase_shapes
        normalized = np.full_like(curves, np.nan, dtype=np.float32)
        np.divide(curves, denominator, out=normalized, where=phase_shapes > 0.03)
        anchor_profiles = []
        for label, selection in zip(("low", "high"), altitude_selections):
            nightly_profiles = []
            for night in sorted(night_counts):
                indices = np.asarray([
                    index for index, record in enumerate(records)
                    if record["night"] == night and bool(selection[index])
                ])
                if indices.size:
                    nightly_profiles.append(np.nanmedian(normalized[indices], axis=0))
            if len(nightly_profiles) < 2:
                raise RuntimeError(
                    f"No hay noches suficientes para la corrección de altura {label} de {name}"
                )
            correction = fill_and_smooth_profile(
                np.nanmedian(np.stack(nightly_profiles), axis=0)
            )
            correction /= max(float(np.median(correction[reference_region])), 1e-4)
            anchor_profiles.append(np.clip(correction, 0.25, 4.0).astype(np.float32))
        altitude_corrections[name] = (anchor_profiles[0], anchor_profiles[1])

    # La parte no circular se representa con el primer armónico direccional:
    # un coeficiente por separación angular que compara el lado del halo que
    # mira al cénit con el que mira al horizonte. También se interpola entre
    # las dos alturas ancla y queda acotado para evitar sobreajuste.
    directional_profiles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for name in CHANNEL_NAMES:
        per_record = []
        for record in records:
            zenith = np.maximum(record["zenith_profiles"][name], 0.0)
            horizon = np.maximum(record["horizon_profiles"][name], 0.0)
            total = zenith + horizon
            anisotropy = np.full_like(total, np.nan, dtype=np.float32)
            np.divide(
                zenith - horizon,
                total,
                out=anisotropy,
                where=np.isfinite(total) & (total > 1.0),
            )
            per_record.append(anisotropy)
        per_record = np.stack(per_record)
        anchor_profiles = []
        for label, selection in zip(("low", "high"), altitude_selections):
            nightly_profiles = []
            for night in sorted(night_counts):
                indices = np.asarray([
                    index for index, record in enumerate(records)
                    if record["night"] == night and bool(selection[index])
                ])
                if indices.size:
                    nightly_profiles.append(np.nanmedian(per_record[indices], axis=0))
            if len(nightly_profiles) < 2:
                raise RuntimeError(
                    f"No hay noches suficientes para la asimetría {label} de {name}"
                )
            anisotropy = fill_and_smooth_signed_profile(
                np.nanmedian(np.stack(nightly_profiles), axis=0)
            )
            anisotropy[centers < 1.5] = 0.0
            weak = np.maximum(
                phase_profiles[name][0], phase_profiles[name][1]
            ) < 0.02
            anisotropy[weak] = 0.0
            anchor_profiles.append(anisotropy.astype(np.float32))
        directional_profiles[name] = (anchor_profiles[0], anchor_profiles[1])

    prepare_output(args.output, args.overwrite)
    prepare_output(args.moon_output, args.overwrite)
    lunar_dir = args.output / "luna_angular"
    brightness_dir = args.output / "brillo"
    color_root = args.output / "canales_blur31"
    lunar_dir.mkdir(parents=True)
    brightness_dir.mkdir()
    color_root.mkdir()
    np.save(brightness_dir / "clear_brightness_reference.npy", base_channels["gray"].astype(np.uint8))
    for name in CHANNEL_NAMES:
        np.save(lunar_dir / f"moon_angular_profile_{name}.npy", final_profiles[name])
        np.save(lunar_dir / f"moon_angular_profile_{name}_low.npy", phase_profiles[name][0])
        np.save(lunar_dir / f"moon_angular_profile_{name}_high.npy", phase_profiles[name][1])
        np.save(
            lunar_dir / f"moon_angular_altitude_correction_{name}_low.npy",
            altitude_corrections[name][0],
        )
        np.save(
            lunar_dir / f"moon_angular_altitude_correction_{name}_high.npy",
            altitude_corrections[name][1],
        )
        np.save(
            lunar_dir / f"moon_angular_directional_anisotropy_{name}_low.npy",
            directional_profiles[name][0],
        )
        np.save(
            lunar_dir / f"moon_angular_directional_anisotropy_{name}_high.npy",
            directional_profiles[name][1],
        )
    for name, index in (("blue", 0), ("green", 1), ("red", 2)):
        directory = color_root / name
        directory.mkdir()
        np.save(directory / "clear_sky_base_without_moon.npy", base_channels[name].astype(np.uint8))
        np.save(directory / f"moon_angular_profile_{name}.npy", final_profiles[name])
        np.save(directory / f"moon_angular_profile_{name}_low.npy", phase_profiles[name][0])
        np.save(directory / f"moon_angular_profile_{name}_high.npy", phase_profiles[name][1])

    used_by_all = np.logical_and.reduce([source_kept[name] for name in CHANNEL_NAMES])
    accepted_metadata: list[dict] = []
    for index, record in enumerate(records):
        accepted_metadata.append({
            "file": record["file"],
            "timestamp": record["timestamp"],
            "altitude_deg": round(record["altitude_deg"], 3),
            "azimuth_deg": round(record["azimuth_deg"], 3),
            "illuminated_fraction": round(record["illuminated_fraction"], 6),
            "used_in_robust_fit": bool(used_by_all[index]),
            "gray_amplitude": round(float(source_amplitudes["gray"][index]), 4),
        })
    metadata = {
        "schema": "moon_angular_profile_v2",
        "process_size": PROCESS_SIZE,
        "scientific_region_min_altitude_deg": MIN_ALTITUDE_DEG,
        "angular_bin_deg": ANGULAR_BIN_DEG,
        "max_separation_deg": MAX_SEPARATION_DEG,
        "profile_reference_region_deg": [PROFILE_REFERENCE_MIN_DEG, PROFILE_REFERENCE_MAX_DEG],
        "phase_profile_anchors": {
            "low_illuminated_fraction": LOW_PHASE_ANCHOR,
            "high_illuminated_fraction": HIGH_PHASE_ANCHOR,
            "interpolation": "linear_clamped",
        },
        "altitude_shape_anchors": {
            "low_altitude_deg": LOW_ALTITUDE_ANCHOR_DEG,
            "high_altitude_deg": HIGH_ALTITUDE_ANCHOR_DEG,
            "low_training_max_altitude_deg": LOW_ALTITUDE_SELECTION_MAX_DEG,
            "high_training_min_altitude_deg": HIGH_ALTITUDE_SELECTION_MIN_DEG,
            "interpolation": "linear_clamped",
            "shape_fade_start_altitude_deg": SHAPE_FADE_START_ALTITUDE_DEG,
            "shape_zero_altitude_deg": SHAPE_ZERO_ALTITUDE_DEG,
        },
        "directional_model": {
            "coordinate": "cosine_from_moon_toward_zenith",
            "formula": "radial_light * clip(1 + anisotropy(separation, moon_altitude) * direction_cosine, 0.2, 2.0)",
            "sector_cosine_min_for_fit": DIRECTION_SECTOR_COSINE_MIN,
            "shape_effect_phase_start": SHAPE_EFFECT_PHASE_START,
            "shape_effect_phase_full": SHAPE_EFFECT_PHASE_FULL,
            "fade_start_altitude_deg": DIRECTION_FADE_START_ALTITUDE_DEG,
            "zero_altitude_deg": DIRECTION_ZERO_ALTITUDE_DEG,
        },
        "amplitude_model": "exp(intercept) * illuminated_fraction**phase_exponent * max(sin(moon_altitude), 0.08)**altitude_exponent",
        "amplitude_coefficients": {
            name: {
                "intercept_log": float(coefficients[name][0]),
                "phase_exponent": float(coefficients[name][1]),
                "altitude_exponent": float(coefficients[name][2]),
            }
            for name in CHANNEL_NAMES
        },
        "sources": {
            "clear_without_moon_used": clear_used,
            "moon_used": accepted_metadata,
            "moon_rejected": rejected,
        },
        "geometry_night_date": calibration_metadata.get("night_date"),
    }
    (lunar_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    (args.output / "manifest.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    args.moon_output.mkdir(parents=True)
    np.save(args.moon_output / "moon_angular_profile_gray.npy", final_profiles["gray"])
    np.save(args.moon_output / "moon_angular_profile_gray_low.npy", phase_profiles["gray"][0])
    np.save(args.moon_output / "moon_angular_profile_gray_high.npy", phase_profiles["gray"][1])
    for label, index in (("low", 0), ("high", 1)):
        np.save(
            args.moon_output / f"moon_angular_altitude_correction_gray_{label}.npy",
            altitude_corrections["gray"][index],
        )
        np.save(
            args.moon_output / f"moon_angular_directional_anisotropy_gray_{label}.npy",
            directional_profiles["gray"][index],
        )
    (args.moon_output / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    write_diagnostics(
        args.output, records, base_channels, final_profiles, phase_profiles,
        altitude_corrections, directional_profiles, coefficients,
        azimuth_grid, altitude_grid, scientific, centers,
    )
    print(f"Modelo angular candidato: {args.output}")
    print(f"Modelo gris angular candidato: {args.moon_output}")
    print(f"Fuentes lunares: {len(records)} válidas; {len(rejected)} descartadas")
    print("Coeficientes grises:", json.dumps(metadata["amplitude_coefficients"]["gray"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
