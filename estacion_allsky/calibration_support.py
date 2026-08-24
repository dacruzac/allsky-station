"""Utilidades compartidas para calibración geométrica y modelo lunar.

Este módulo solo carga artefactos de calibración activos. La creación de
referencias a partir de fotografías fuente se realiza y valida en el PC.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import cv2
import numpy as np

from app import config
from .astronomy import ASTROPY_AVAILABLE, get_moon_context


def _load_geometry():
    geometry_path = config.ACTIVE_CALIBRATION_DIR / "pixel_geometry.py"
    if not geometry_path.is_file():
        raise FileNotFoundError(f"No existe la geometría activa: {geometry_path}")
    spec = importlib.util.spec_from_file_location("allsky_geometry", geometry_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"No se pudo cargar la geometría: {geometry_path}")
    geometry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(geometry)
    if not hasattr(geometry, "horizontal_to_pixel"):
        raise RuntimeError("La geometría activa no contiene horizontal_to_pixel().")
    return geometry, geometry_path


def _create_scientific_mask(geometry):
    points = []
    for azimuth_deg in range(360):
        x, y = geometry.horizontal_to_pixel(azimuth_deg, config.CLOUD_COVER_MIN_ALTITUDE_DEG)
        points.append([round(x), round(y)])
    full_mask = np.zeros(
        (config.CLOUD_COVER_IMAGE_SIZE, config.CLOUD_COVER_IMAGE_SIZE), dtype=np.uint8
    )
    cv2.fillPoly(full_mask, [np.array(points, dtype=np.int32)], 255)
    return cv2.resize(
        full_mask,
        (config.CLOUD_COVER_PROCESS_SIZE, config.CLOUD_COVER_PROCESS_SIZE),
        interpolation=cv2.INTER_NEAREST,
    )


def _create_sky_area_weights(geometry, scientific_mask):
    """Ángulo sólido aproximado representado por cada píxel procesado."""
    size = config.CLOUD_COVER_PROCESS_SIZE
    scale_to_original = config.CLOUD_COVER_IMAGE_SIZE / size
    coordinates = (np.arange(size, dtype=np.float64) + 0.5) * scale_to_original
    x_grid, y_grid = np.meshgrid(coordinates, coordinates)
    radius = np.hypot(x_grid - geometry.CX, y_grid - geometry.CY)
    scale = float(geometry.SCALE)
    model = getattr(geometry, "MODEL", "polynomial")

    if model == "equidistant":
        theta = radius / scale
        radial_derivative = np.full_like(radius, scale)
    elif model == "equisolid":
        theta = 2.0 * np.arcsin(np.clip(radius / (2.0 * scale), 0.0, 1.0))
        radial_derivative = scale * np.cos(theta / 2.0)
    elif model == "stereographic":
        theta = 2.0 * np.arctan(radius / (2.0 * scale))
        radial_derivative = scale / np.cos(theta / 2.0) ** 2
    elif model == "orthographic":
        theta = np.arcsin(np.clip(radius / scale, 0.0, 1.0))
        radial_derivative = scale * np.cos(theta)
    else:
        k3 = float(getattr(geometry, "K3", 0.0))
        theta = radius / scale
        for _ in range(8):
            radial_value = scale * (theta + k3 * theta ** 3)
            radial_derivative = scale * (1.0 + 3.0 * k3 * theta ** 2)
            theta -= (radial_value - radius) / np.maximum(radial_derivative, 1e-12)
        radial_derivative = scale * (1.0 + 3.0 * k3 * theta ** 2)

    weights = np.sin(theta) / np.maximum(radius * radial_derivative, 1e-12)
    weights[radius < 1e-9] = 1.0 / scale ** 2
    weights *= scale_to_original ** 2
    weights[scientific_mask == 0] = 0.0
    return weights


def pixel_to_horizontal_grid(geometry, size):
    """Devolver azimut y altura para cada píxel de una imagen reducida."""
    if size <= 0:
        raise ValueError("El tamaño de la cuadrícula debe ser positivo")

    scale_to_original = config.CLOUD_COVER_IMAGE_SIZE / size
    coordinates = (np.arange(size, dtype=np.float64) + 0.5) * scale_to_original
    x_grid, y_grid = np.meshgrid(coordinates, coordinates)
    dx = x_grid - float(geometry.CX)
    parity = -1.0 if getattr(geometry, "MIRRORED", False) else 1.0
    dy = (y_grid - float(geometry.CY)) * parity
    radius = np.hypot(dx, dy)
    projection = getattr(geometry, "MODEL", "polynomial")
    scale = float(geometry.SCALE)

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
        for _ in range(8):
            radial_value = scale * (theta + k3 * theta ** 3)
            radial_derivative = scale * (1.0 + 3.0 * k3 * theta ** 2)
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
    azimuth_deg = np.degrees(np.arctan2(world_x, world_y)) % 360.0
    altitude_deg = np.degrees(np.arcsin(np.clip(world_z, -1.0, 1.0)))
    return azimuth_deg.astype(np.float32), altitude_deg.astype(np.float32)


def _preprocess_image(image_path, scientific_mask):
    # ``imread`` de OpenCV puede fallar en Windows con rutas que incluyen
    # caracteres acentuados (p. ej. ``Calibración``). Leer los bytes conserva
    # el mismo decodificador y también funciona sin cambios en la Raspi.
    try:
        encoded = np.fromfile(image_path, dtype=np.uint8)
        image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    except OSError:
        image = None
    expected_shape = (config.CLOUD_COVER_IMAGE_SIZE, config.CLOUD_COVER_IMAGE_SIZE)
    if image is None or image.shape[:2] != expected_shape:
        return None
    small_image = cv2.resize(
        image,
        (config.CLOUD_COVER_PROCESS_SIZE, config.CLOUD_COVER_PROCESS_SIZE),
        interpolation=cv2.INTER_AREA,
    )
    gray = cv2.cvtColor(small_image, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(
        gray,
        (config.CLOUD_COVER_BLUR_KERNEL, config.CLOUD_COVER_BLUR_KERNEL),
        0,
    )
    blurred[scientific_mask == 0] = 0
    return small_image, blurred


def _load_moon_model(logger):
    if not config.CLOUD_MOON_MODEL_FILE.is_file():
        logger.warning("No existe el modelo lunar activo: %s", config.CLOUD_MOON_MODEL_FILE)
        return None
    try:
        model = np.load(config.CLOUD_MOON_MODEL_FILE).astype(np.float32)
        expected_size = 2 * config.CLOUD_MOON_MODEL_RADIUS + 1
        if model.shape != (expected_size, expected_size):
            raise ValueError(f"forma {model.shape}; se esperaba {(expected_size, expected_size)}")
        metadata = {}
        if config.CLOUD_MOON_MODEL_METADATA_FILE.is_file():
            metadata = json.loads(config.CLOUD_MOON_MODEL_METADATA_FILE.read_text(encoding="utf-8"))
        if not metadata.get("phase_normalized", False):
            raise ValueError("faltan metadatos de normalización por fase lunar")
        if metadata.get("minimum_radius_px") != config.CLOUD_MOON_MIN_RADIUS:
            raise ValueError("el radio mínimo no coincide con la configuración")
        if not np.isclose(
            float(metadata.get("illumination_exponent", -1)),
            float(config.CLOUD_MOON_ILLUMINATION_EXPONENT),
        ):
            raise ValueError("el exponente de fase no coincide con la configuración")
        return {"image": model, "metadata": metadata}
    except Exception as error:
        logger.warning("Modelo lunar activo no disponible: %s", error)
        return None


def load_angular_moon_model(directory, channels=("gray", "blue", "green", "red")):
    """Cargar un perfil lunar en separación angular real.

    Los perfiles se generan a partir de fotografías despejadas. El metadato
    conserva el ajuste empírico con la fase iluminada y la altura lunar, para
    que el mismo modelo sea válido para cualquier posición de la bóveda.
    """
    directory = Path(directory)
    metadata_path = directory / "metadata.json"
    if not metadata_path.is_file():
        raise FileNotFoundError(f"No existe el metadato del modelo angular: {metadata_path}")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    schema = metadata.get("schema")
    if schema not in {"moon_angular_profile_v1", "moon_angular_profile_v2"}:
        raise ValueError("El modelo lunar angular tiene un esquema no compatible")
    bin_deg = float(metadata.get("angular_bin_deg", 0.0))
    max_separation = float(metadata.get("max_separation_deg", 0.0))
    if bin_deg <= 0.0 or max_separation <= bin_deg:
        raise ValueError("El modelo lunar angular no define un muestreo válido")
    coefficients = metadata.get("amplitude_coefficients", {})
    anchors = metadata.get("phase_profile_anchors", {})
    try:
        low_anchor = float(anchors["low_illuminated_fraction"])
        high_anchor = float(anchors["high_illuminated_fraction"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("El modelo lunar angular no define anclas de fase válidas") from error
    if not 0.0 < low_anchor < high_anchor <= 1.0:
        raise ValueError("Las anclas de fase del modelo angular no son válidas")
    if schema == "moon_angular_profile_v2":
        altitude_anchors = metadata.get("altitude_shape_anchors", {})
        try:
            low_altitude_anchor = float(altitude_anchors["low_altitude_deg"])
            high_altitude_anchor = float(altitude_anchors["high_altitude_deg"])
            shape_fade_start_altitude = float(
                altitude_anchors.get("shape_fade_start_altitude_deg", 90.0)
            )
            shape_zero_altitude = float(
                altitude_anchors.get("shape_zero_altitude_deg", 90.0)
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("El modelo lunar angular no define anclas de altura válidas") from error
        if not 0.0 <= low_altitude_anchor < high_altitude_anchor <= 90.0:
            raise ValueError("Las anclas de altura del modelo angular no son válidas")
        if not 0.0 <= shape_fade_start_altitude <= shape_zero_altitude <= 90.0:
            raise ValueError("La regularización de forma cerca del cénit no es válida")
        directional_metadata = metadata.get("directional_model", {})
        try:
            shape_effect_phase_start = float(
                directional_metadata["shape_effect_phase_start"]
            )
            shape_effect_phase_full = float(
                directional_metadata["shape_effect_phase_full"]
            )
            direction_fade_start_altitude = float(
                directional_metadata.get("fade_start_altitude_deg", 90.0)
            )
            direction_zero_altitude = float(
                directional_metadata.get("zero_altitude_deg", 90.0)
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("El modelo lunar no define la transición de forma por fase") from error
        if not 0.0 <= shape_effect_phase_start < shape_effect_phase_full <= 1.0:
            raise ValueError("La transición de forma por fase no es válida")
        if not (
            0.0 <= direction_fade_start_altitude
            <= direction_zero_altitude <= 90.0
        ):
            raise ValueError("La transición direccional por altura no es válida")
    else:
        low_altitude_anchor, high_altitude_anchor = 0.0, 90.0
        shape_fade_start_altitude, shape_zero_altitude = 90.0, 90.0
        shape_effect_phase_start, shape_effect_phase_full = 1.0, 1.0
        direction_fade_start_altitude, direction_zero_altitude = 90.0, 90.0
    profiles = {}
    phase_profiles = {}
    altitude_corrections = {}
    directional_anisotropy = {}
    expected_points = int(round(max_separation / bin_deg)) + 1
    for channel in channels:
        path = directory / f"moon_angular_profile_{channel}.npy"
        if not path.is_file():
            raise FileNotFoundError(f"No existe el perfil angular {channel}: {path}")
        profile = np.load(path).astype(np.float32)
        if profile.ndim != 1 or profile.size != expected_points:
            raise ValueError(
                f"El perfil angular {channel} tiene forma {profile.shape}; "
                f"se esperaban {expected_points} puntos"
            )
        values = coefficients.get(channel, {})
        try:
            coefficient = np.asarray([
                float(values["intercept_log"]),
                float(values["phase_exponent"]),
                float(values["altitude_exponent"]),
            ], dtype=np.float32)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Faltan coeficientes del canal angular {channel}") from error
        if not np.all(np.isfinite(profile)) or not np.all(np.isfinite(coefficient)):
            raise ValueError(f"El modelo angular {channel} contiene valores no finitos")
        anchors_for_channel = []
        for label in ("low", "high"):
            anchor_path = directory / f"moon_angular_profile_{channel}_{label}.npy"
            if not anchor_path.is_file():
                raise FileNotFoundError(f"No existe el perfil angular {channel} de fase {label}: {anchor_path}")
            anchor_profile = np.load(anchor_path).astype(np.float32)
            if anchor_profile.shape != profile.shape or not np.all(np.isfinite(anchor_profile)):
                raise ValueError(f"El perfil angular {channel} de fase {label} no es compatible")
            anchors_for_channel.append(anchor_profile)
        profiles[channel] = profile
        phase_profiles[channel] = tuple(anchors_for_channel)
        if schema == "moon_angular_profile_v2":
            altitude_for_channel = []
            directional_for_channel = []
            for label in ("low", "high"):
                altitude_path = directory / f"moon_angular_altitude_correction_{channel}_{label}.npy"
                directional_path = directory / f"moon_angular_directional_anisotropy_{channel}_{label}.npy"
                if not altitude_path.is_file() or not directional_path.is_file():
                    raise FileNotFoundError(
                        f"Faltan perfiles de altura/dirección {label} para {channel}"
                    )
                altitude_profile = np.load(altitude_path).astype(np.float32)
                directional_profile = np.load(directional_path).astype(np.float32)
                if (
                    altitude_profile.shape != profile.shape
                    or directional_profile.shape != profile.shape
                    or not np.all(np.isfinite(altitude_profile))
                    or not np.all(np.isfinite(directional_profile))
                ):
                    raise ValueError(
                        f"Los perfiles de altura/dirección {label} de {channel} no son compatibles"
                    )
                altitude_for_channel.append(altitude_profile)
                directional_for_channel.append(directional_profile)
            altitude_corrections[channel] = tuple(altitude_for_channel)
            directional_anisotropy[channel] = tuple(directional_for_channel)
        else:
            altitude_corrections[channel] = (
                np.ones_like(profile, dtype=np.float32),
                np.ones_like(profile, dtype=np.float32),
            )
            directional_anisotropy[channel] = (
                np.zeros_like(profile, dtype=np.float32),
                np.zeros_like(profile, dtype=np.float32),
            )
        coefficients[channel] = coefficient
    centers = (np.arange(expected_points, dtype=np.float32) + 0.5) * bin_deg
    return {
        "profiles": profiles,
        "phase_profiles": phase_profiles,
        "phase_anchors": (low_anchor, high_anchor),
        "altitude_corrections": altitude_corrections,
        "directional_anisotropy": directional_anisotropy,
        "altitude_anchors": (low_altitude_anchor, high_altitude_anchor),
        "shape_altitude_fade_range": (
            shape_fade_start_altitude,
            shape_zero_altitude,
        ),
        "shape_effect_phase_range": (
            shape_effect_phase_start,
            shape_effect_phase_full,
        ),
        "direction_altitude_fade_range": (
            direction_fade_start_altitude,
            direction_zero_altitude,
        ),
        "coefficients": coefficients,
        "centers_deg": centers,
        "max_separation_deg": max_separation,
        "metadata": metadata,
    }


def render_angular_moon_light(
    model,
    moon_info,
    azimuth_grid,
    altitude_grid,
    scientific_mask,
    channel="gray",
):
    """Devolver la contribución lunar esperada para cada píxel procesado."""
    output = np.zeros_like(azimuth_grid, dtype=np.float32)
    if model is None or moon_info is None:
        return output
    try:
        moon_altitude = float(moon_info["altitude_deg"])
        moon_azimuth = float(moon_info["azimuth_deg"])
        illuminated_fraction = float(moon_info["illuminated_fraction"])
    except (KeyError, TypeError, ValueError):
        return output
    if moon_altitude <= 0.0 or illuminated_fraction <= 0.0:
        return output
    profile = model["profiles"][channel]
    low_anchor, high_anchor = model["phase_anchors"]
    blend = np.clip(
        (illuminated_fraction - low_anchor) / (high_anchor - low_anchor), 0.0, 1.0
    )
    low_profile, high_profile = model["phase_profiles"][channel]
    profile = (1.0 - blend) * low_profile + blend * high_profile
    low_altitude_anchor, high_altitude_anchor = model["altitude_anchors"]
    altitude_blend = np.clip(
        (moon_altitude - low_altitude_anchor)
        / max(high_altitude_anchor - low_altitude_anchor, 1e-6),
        0.0,
        1.0,
    )
    low_altitude_profile, high_altitude_profile = model["altitude_corrections"][channel]
    altitude_correction = (
        (1.0 - altitude_blend) * low_altitude_profile
        + altitude_blend * high_altitude_profile
    )
    shape_phase_start, shape_phase_full = model["shape_effect_phase_range"]
    if shape_phase_full > shape_phase_start:
        shape_effect = np.clip(
            (illuminated_fraction - shape_phase_start)
            / (shape_phase_full - shape_phase_start),
            0.0,
            1.0,
        )
    else:
        shape_effect = 0.0
    shape_fade_start, shape_zero_altitude = model["shape_altitude_fade_range"]
    if shape_zero_altitude > shape_fade_start:
        shape_altitude_effect = np.clip(
            (shape_zero_altitude - moon_altitude)
            / (shape_zero_altitude - shape_fade_start),
            0.0,
            1.0,
        )
        shape_effect *= shape_altitude_effect
    profile = profile * (1.0 + shape_effect * (altitude_correction - 1.0))
    intercept, phase_exponent, altitude_exponent = model["coefficients"][channel]
    phase = max(illuminated_fraction, 0.01)
    altitude_factor = max(float(np.sin(np.radians(moon_altitude))), 0.08)
    strength = float(np.exp(intercept) * phase ** phase_exponent * altitude_factor ** altitude_exponent)
    azimuth = np.radians(azimuth_grid)
    altitude = np.radians(altitude_grid)
    moon_azimuth_rad = np.radians(moon_azimuth)
    moon_altitude_rad = np.radians(moon_altitude)
    cosine = (
        np.sin(altitude) * np.sin(moon_altitude_rad)
        + np.cos(altitude) * np.cos(moon_altitude_rad) * np.cos(azimuth - moon_azimuth_rad)
    )
    separation = np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0)))
    output = np.interp(
        separation,
        model["centers_deg"],
        profile,
        left=float(profile[0]),
        right=0.0,
    ).astype(np.float32)
    low_directional, high_directional = model["directional_anisotropy"][channel]
    directional_profile = (
        (1.0 - altitude_blend) * low_directional
        + altitude_blend * high_directional
    )
    anisotropy = np.interp(
        separation,
        model["centers_deg"],
        directional_profile,
        left=float(directional_profile[0]),
        right=0.0,
    ).astype(np.float32)
    separation_rad = np.radians(separation.astype(np.float64))
    pixel_altitude_rad = np.radians(altitude_grid.astype(np.float64))
    moon_altitude_rad = np.radians(moon_altitude)
    denominator = np.cos(moon_altitude_rad) * np.sin(separation_rad)
    numerator = (
        np.sin(pixel_altitude_rad)
        - np.sin(moon_altitude_rad) * np.cos(separation_rad)
    )
    direction_cosine = np.zeros_like(separation_rad)
    np.divide(
        numerator,
        denominator,
        out=direction_cosine,
        where=np.abs(denominator) > 1e-6,
    )
    direction_cosine = np.clip(direction_cosine, -1.0, 1.0)
    direction_fade_start, direction_zero_altitude = model[
        "direction_altitude_fade_range"
    ]
    if direction_zero_altitude > direction_fade_start:
        direction_altitude_effect = np.clip(
            (direction_zero_altitude - moon_altitude)
            / (direction_zero_altitude - direction_fade_start),
            0.0,
            1.0,
        )
    else:
        direction_altitude_effect = 1.0
    output *= np.clip(
        1.0
        + shape_effect * direction_altitude_effect * anisotropy * direction_cosine,
        0.2,
        2.0,
    )
    output *= strength
    output[scientific_mask == 0] = 0.0
    return output


def _moon_position(timestamp, geometry):
    if not ASTROPY_AVAILABLE or timestamp is None:
        return None
    moon_context = get_moon_context(timestamp)
    altitude_deg = moon_context.get("altitude_deg")
    azimuth_deg = moon_context.get("azimuth_deg")
    illuminated_fraction = moon_context.get("illuminated_fraction")
    if altitude_deg is None or azimuth_deg is None or illuminated_fraction is None or altitude_deg <= 0:
        return None
    # El corrector temporal solo necesita un centro cuando el disco entra en
    # la imagen. Si la Luna está sobre el horizonte pero fuera de la bóveda
    # calibrada, no hay corrección local que aplicar y se conserva la imagen.
    try:
        full_x, full_y = geometry.horizontal_to_pixel(azimuth_deg, altitude_deg)
    except ValueError:
        return None
    scale = config.CLOUD_COVER_PROCESS_SIZE / config.CLOUD_COVER_IMAGE_SIZE
    center = (round(full_x * scale), round(full_y * scale))
    if not (0 <= center[0] < config.CLOUD_COVER_PROCESS_SIZE and 0 <= center[1] < config.CLOUD_COVER_PROCESS_SIZE):
        return None
    return {
        "center": center,
        "azimuth_deg": float(azimuth_deg),
        "altitude_deg": float(altitude_deg),
        "illuminated_fraction": float(illuminated_fraction),
        "illuminated_fraction_pct": float(moon_context["illuminated_fraction_pct"]),
    }


def _moon_radius_for_illumination(illuminated_fraction):
    fraction = float(np.clip(illuminated_fraction, 0.0, 1.0))
    span = config.CLOUD_MOON_MODEL_RADIUS - config.CLOUD_MOON_MIN_RADIUS
    return int(round(config.CLOUD_MOON_MIN_RADIUS + span * np.sqrt(fraction)))


def _phase_strength(illuminated_fraction):
    return float(np.clip(illuminated_fraction, 0.0, 1.0)) ** config.CLOUD_MOON_ILLUMINATION_EXPONENT


def _moon_radius_mask(radius):
    model_radius = config.CLOUD_MOON_MODEL_RADIUS
    coordinates = np.arange(2 * model_radius + 1, dtype=np.float32) - model_radius
    x_grid, y_grid = np.meshgrid(coordinates, coordinates)
    distance = np.hypot(x_grid, y_grid)
    feather = max(1, config.CLOUD_MOON_MODEL_FEATHER_PIXELS)
    mask = np.clip((radius - distance) / feather, 0.0, 1.0)
    mask[distance <= radius - feather] = 1.0
    return mask


def _place_moon_model(moon_model, center, illuminated_fraction):
    radius = config.CLOUD_MOON_MODEL_RADIUS
    effective_radius = _moon_radius_for_illumination(illuminated_fraction)
    local_model = (
        moon_model["image"]
        * _phase_strength(illuminated_fraction)
        * _moon_radius_mask(effective_radius)
    )
    canvas = np.zeros(
        (config.CLOUD_COVER_PROCESS_SIZE, config.CLOUD_COVER_PROCESS_SIZE), dtype=np.float32
    )
    padded = cv2.copyMakeBorder(canvas, radius, radius, radius, radius, cv2.BORDER_CONSTANT)
    x, y = center
    padded[y:y + 2 * radius + 1, x:x + 2 * radius + 1] = local_model
    return padded[radius:-radius, radius:-radius], effective_radius


def _clean_mask(initial_mask, scientific_mask):
    """Eliminar puntos aislados y cerrar huecos dentro de la máscara científica."""
    morph_kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE,
        (config.CLOUD_COVER_MORPH_KERNEL, config.CLOUD_COVER_MORPH_KERNEL),
    )
    cleaned_mask = cv2.morphologyEx(initial_mask, cv2.MORPH_OPEN, morph_kernel)
    cleaned_mask = cv2.morphologyEx(cleaned_mask, cv2.MORPH_CLOSE, morph_kernel)
    cleaned_mask[scientific_mask == 0] = 0
    return cleaned_mask
