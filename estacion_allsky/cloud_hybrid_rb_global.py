"""Detector definitivo: brillo esperado, cambio temporal y R/B global.

La mascara final combina las tres evidencias validadas en las pruebas locales:
brillo positivo o negativo frente al cielo esperado, cambio temporal positivo y
R/B actual/esperado mayor que el umbral. Este modulo es el usado por ``main``.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from app import config
from app.modules.noches import night_id_for_datetime
from .astronomy import ASTROPY_AVAILABLE, get_moon_context, get_solar_altitude
from . import calibration_support as temporal_reference


_COLOR_NAMES = ("blue", "green", "red")


def create_cloud_cover_state():
    """Crear el estado en memoria del detector para la noche actual."""
    return {
        "prepared_night": None,
        "brightness_reference": None,
        "scientific_mask": None,
        "sky_area_weights": None,
        "previous_temporal_gray": None,
        "geometry": None,
        "moon_angular_model": None,
        "angular_azimuth_grid": None,
        "angular_altitude_grid": None,
        "color_models": None,
    }


def _load_array(path, expected_shape, name, dtype=np.float32):
    if not Path(path).is_file():
        raise FileNotFoundError(f"No existe {name}: {path}")
    result = np.load(path).astype(dtype)
    if result.shape != expected_shape:
        raise ValueError(f"{name} tiene forma {result.shape}; se esperaba {expected_shape}")
    return result


def _load_production_calibrations():
    """Cargar las referencias fijas y el modelo lunar angular validado."""
    size = config.CLOUD_COVER_PROCESS_SIZE
    brightness_reference = _load_array(
        config.CLOUD_RB_GLOBAL_BRIGHTNESS_REFERENCE_FILE,
        (size, size),
        "la referencia de brillo",
        dtype=np.uint8,
    )
    moon_angular_model = temporal_reference.load_angular_moon_model(
        config.CLOUD_RB_GLOBAL_MOON_MODEL_DIR
    )
    color_models = {}
    for name in _COLOR_NAMES:
        directory = config.CLOUD_RB_GLOBAL_COLOR_MODEL_ROOT / name
        color_models[name] = _load_array(
            directory / "clear_sky_base_without_moon.npy",
            (size, size),
            f"la referencia {name}",
            dtype=np.uint8,
        )
    return brightness_reference, moon_angular_model, color_models


def _moon_metadata(timestamp, geometry):
    moon = get_moon_context(timestamp)
    metadata = {
        "altitude_deg": moon.get("altitude_deg"),
        "azimuth_deg": moon.get("azimuth_deg"),
        "illuminated_fraction": moon.get("illuminated_fraction"),
        "illuminated_fraction_pct": moon.get("illuminated_fraction_pct"),
        "center": None,
    }
    if (
        metadata["altitude_deg"] is None
        or metadata["azimuth_deg"] is None
        or metadata["illuminated_fraction"] is None
    ):
        return metadata

    if metadata["altitude_deg"] <= 0:
        return metadata

    # La contribución angular puede seguir alcanzando el borde de la bóveda
    # aunque el centro de la Luna quede fuera del campo de la cámara. En ese
    # caso no hay centro que anotar en el debug, pero tampoco debe abortarse
    # la detección ni eliminarse el modelo lunar esperado.
    try:
        full_x, full_y = geometry.horizontal_to_pixel(
            metadata["azimuth_deg"], metadata["altitude_deg"]
        )
    except ValueError:
        return metadata
    scale = config.CLOUD_COVER_PROCESS_SIZE / config.CLOUD_COVER_IMAGE_SIZE
    center = (round(full_x * scale), round(full_y * scale))
    if 0 <= center[0] < config.CLOUD_COVER_PROCESS_SIZE and 0 <= center[1] < config.CLOUD_COVER_PROCESS_SIZE:
        metadata["center"] = center
    return metadata


def _expected_clear_sky(
    base,
    moon_angular_model,
    moon,
    azimuth_grid,
    altitude_grid,
    scientific_mask,
    channel="gray",
):
    """Construir el cielo despejado esperado para un canal y un instante."""
    lunar_light = temporal_reference.render_angular_moon_light(
        moon_angular_model,
        moon,
        azimuth_grid,
        altitude_grid,
        scientific_mask,
        channel,
    )
    expected = base.astype(np.float32) + lunar_light
    expected[scientific_mask == 0] = 0
    return np.clip(expected, 0, 255).astype(np.uint8)


def _expected_color_sky(
    color_models,
    moon_angular_model,
    moon,
    azimuth_grid,
    altitude_grid,
    scientific_mask,
):
    channels = [
        _expected_clear_sky(
            color_models[name], moon_angular_model, moon, azimuth_grid, altitude_grid, scientific_mask, name
        )
        for name in _COLOR_NAMES
    ]
    return cv2.merge(channels)


def _temporal_gray(
    gray, timestamp, geometry, moon_angular_model, azimuth_grid, altitude_grid, scientific_mask
):
    """Quitar al temporal la misma luz lunar angular del cielo esperado."""
    moon_info = temporal_reference._moon_position(timestamp, geometry)
    lunar_light = temporal_reference.render_angular_moon_light(
        moon_angular_model, moon_info, azimuth_grid, altitude_grid, scientific_mask, "gray"
    )
    return np.clip(gray.astype(np.float32) - lunar_light, 0, 255).astype(np.uint8)


def _clean_mask(mask, scientific_mask):
    return temporal_reference._clean_mask(mask, scientific_mask)


def _signed_display(values):
    result = np.zeros((*values.shape, 3), dtype=np.uint8)
    result[:, :, 2] = np.clip(values, 0, 60).astype(np.uint8) * 4
    result[:, :, 0] = np.clip(-values, 0, 60).astype(np.uint8) * 4
    return result


def _ratio_display(values, valid):
    result = np.rint(np.clip(values - 1.0, 0.0, 1.0) * 255.0).astype(np.uint8)
    result[~valid] = 0
    return result


def _labelled(image, title):
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    panel = image.copy()
    cv2.rectangle(panel, (0, 0), (min(700, panel.shape[1]), 38), (0, 0, 0), -1)
    cv2.putText(panel, title, (12, 27), cv2.FONT_HERSHEY_SIMPLEX, 0.66, (255, 255, 255), 1, cv2.LINE_AA)
    return panel


def _annotate_overlay(overlay, pixel_percent, moon, solar_altitude, color_percent):
    moon_altitude = moon.get("altitude_deg")
    illumination = moon.get("illuminated_fraction_pct")
    moon_text = "Luna: N/D"
    if moon_altitude is not None and illumination is not None:
        moon_text = f"Luna: altura {moon_altitude:.1f} deg | disco iluminado {illumination:.1f} %"
    solar_text = "Sol: N/D" if solar_altitude is None else f"Sol: {solar_altitude:.1f} deg"
    lines = [
        f"Delta brillo: +{config.CLOUD_COVER_BRIGHTNESS_DELTA_THRESHOLD} / -{config.CLOUD_COVER_NEGATIVE_BRIGHTNESS_DELTA_THRESHOLD} | Delta temporal: +{config.CLOUD_COVER_TEMPORAL_DELTA_THRESHOLD}",
        f"(R/B) actual / esperado > {config.CLOUD_RB_GLOBAL_COLOR_RATIO_THRESHOLD:.2f} | R/B global: {color_percent:.1f} %",
        f"Nubosidad total: {pixel_percent:.1f} %",
        moon_text,
        solar_text,
    ]
    for line_number, text in enumerate(lines):
        y = 65 + line_number * 28
        cv2.putText(overlay, text, (12, y), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(overlay, text, (12, y), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (255, 255, 255), 1, cv2.LINE_AA)
    return overlay


def _save_debug(
    image_small,
    expected_gray,
    scientific_mask,
    brightness_residual,
    ratio_metric,
    brightness_positive_mask,
    attenuation_mask,
    temporal_mask,
    color_mask,
    cloud_mask,
    output_root,
    filename,
    pixel_percent,
    sky_area_percent,
    moon,
    solar_altitude,
):
    root = output_root / config.DEBUG_ROOT_FOLDER / config.DEBUG_CLOUDS_FOLDER
    differences = root / "differences"
    masks = root / "masks"
    overlays = root / "overlay"
    debug = root / "debug"
    for directory in (differences, masks, overlays, debug):
        directory.mkdir(parents=True, exist_ok=True)

    valid = scientific_mask > 0
    brightness_mask = cv2.bitwise_or(brightness_positive_mask, attenuation_mask)
    base_hybrid_mask = cv2.bitwise_or(brightness_mask, temporal_mask)
    color_percent = 100.0 * np.count_nonzero(color_mask[valid]) / np.count_nonzero(valid)
    overlay = image_small.copy()
    overlay[~valid] = (overlay[~valid] * 0.35).astype(np.uint8)
    red = cv2.addWeighted(overlay, 0.55, np.full_like(overlay, (0, 0, 255)), 0.45, 0)
    blue = cv2.addWeighted(overlay, 0.55, np.full_like(overlay, (255, 0, 0)), 0.45, 0)
    cyan = cv2.addWeighted(overlay, 0.55, np.full_like(overlay, (255, 255, 0)), 0.45, 0)
    magenta = cv2.addWeighted(overlay, 0.55, np.full_like(overlay, (255, 0, 255)), 0.45, 0)
    orange = cv2.addWeighted(overlay, 0.55, np.full_like(overlay, (0, 165, 255)), 0.45, 0)
    positive_only = np.logical_and(brightness_positive_mask == 255, temporal_mask == 0)
    positive_both = np.logical_and(brightness_positive_mask == 255, temporal_mask == 255)
    temporal_only = np.logical_and(brightness_mask == 0, temporal_mask == 255)
    overlay[positive_only] = red[positive_only]
    overlay[temporal_only] = cyan[temporal_only]
    overlay[positive_both] = magenta[positive_both]
    overlay[attenuation_mask == 255] = blue[attenuation_mask == 255]
    color_only = np.logical_and(color_mask == 255, base_hybrid_mask == 0)
    overlay[color_only] = orange[color_only]
    overlay = _annotate_overlay(overlay, pixel_percent, moon, solar_altitude, color_percent)

    stem = Path(filename).stem
    brightness_display = _signed_display(brightness_residual)
    ratio_display = _ratio_display(ratio_metric, valid)
    cv2.imwrite(str(differences / f"{stem}_expected_clear_sky.png"), expected_gray)
    cv2.imwrite(str(differences / f"{stem}_brightness_residual_signed.png"), brightness_display)
    cv2.imwrite(str(differences / f"{stem}_rb_global_ratio.png"), ratio_display)
    cv2.imwrite(str(masks / f"{stem}_mask.png"), cloud_mask)
    cv2.imwrite(str(masks / f"{stem}_brightness_mask.png"), brightness_mask)
    cv2.imwrite(str(masks / f"{stem}_attenuation_mask.png"), attenuation_mask)
    cv2.imwrite(str(masks / f"{stem}_temporal_mask.png"), temporal_mask)
    cv2.imwrite(str(masks / f"{stem}_rb_global_mask.png"), color_mask)
    cv2.imwrite(str(overlays / f"{stem}_overlay.jpg"), overlay, [cv2.IMWRITE_JPEG_QUALITY, 92])
    mosaic = cv2.vconcat([
        cv2.hconcat([
            _labelled(image_small, "Imagen original"),
            _labelled(expected_gray, "Cielo despejado esperado"),
            _labelled(cloud_mask, "Mascara total"),
        ]),
        cv2.hconcat([
            _labelled(brightness_display, "Diferencia de brillo: rojo +, azul -"),
            _labelled(ratio_display, f"(R/B) actual / esperado: blanco > {config.CLOUD_RB_GLOBAL_COLOR_RATIO_THRESHOLD:.2f}"),
            _labelled(overlay, "Overlay"),
        ]),
    ])
    cv2.imwrite(str(debug / f"{stem}_debug.jpg"), mosaic, [cv2.IMWRITE_JPEG_QUALITY, 92])


def _save_brightness_cloud_mask(image_path, cloud_mask, timestamp):
    """Conservar la máscara final ligera que necesita el producto de brillo.

    No depende del interruptor de depuración de nubes: la ventana horaria se
    ejecuta en otro proceso y necesita reutilizar exactamente esta máscara.
    """
    directory = (
        config.BRIGHTNESS_MAP_CACHE_ROOT
        / "cloud_masks"
        / night_id_for_datetime(timestamp)
    )
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f"{Path(image_path).stem}_mask.png"
    if not cv2.imwrite(str(output), cloud_mask):
        raise RuntimeError(f"No se pudo guardar máscara para brillo: {output}")


def prepare_reference_for_night(timestamp, mode, state, logger):
    """Cargar una vez por noche las calibraciones fijas del metodo definitivo."""
    if not config.CLOUD_COVER_ENABLED or mode == config.MODE_DAY:
        return False

    night_id = night_id_for_datetime(timestamp)
    if state["prepared_night"] == night_id:
        return state["brightness_reference"] is not None
    state["prepared_night"] = night_id
    state["previous_temporal_gray"] = None

    try:
        if not any((
            config.CLOUD_METHOD_BRIGHTNESS_ENABLED,
            config.CLOUD_METHOD_TEMPORAL_ENABLED,
            config.CLOUD_METHOD_RB_ENABLED,
        )):
            raise ValueError("active al menos un método de detección de nubes")
        if config.CLOUD_COVER_BLUR_KERNEL <= 0 or config.CLOUD_COVER_BLUR_KERNEL % 2 == 0:
            raise ValueError("CLOUD_COVER_BLUR_KERNEL debe ser impar y mayor que cero")
        if config.CLOUD_RB_GLOBAL_COLOR_BLUR_KERNEL <= 0 or config.CLOUD_RB_GLOBAL_COLOR_BLUR_KERNEL % 2 == 0:
            raise ValueError("CLOUD_RB_GLOBAL_COLOR_BLUR_KERNEL debe ser impar y mayor que cero")
        if config.CLOUD_COVER_MORPH_KERNEL <= 0 or config.CLOUD_COVER_MORPH_KERNEL % 2 == 0:
            raise ValueError("CLOUD_COVER_MORPH_KERNEL debe ser impar y mayor que cero")
        if not ASTROPY_AVAILABLE:
            raise RuntimeError("astropy es obligatorio para el modelo lunar de produccion")

        geometry, _ = temporal_reference._load_geometry()
        scientific_mask = temporal_reference._create_scientific_mask(geometry)
        azimuth_grid, altitude_grid = temporal_reference.pixel_to_horizontal_grid(
            geometry, config.CLOUD_COVER_PROCESS_SIZE
        )
        brightness_reference, moon_angular_model, color_models = _load_production_calibrations()
        brightness_reference[scientific_mask == 0] = 0
        state.update({
            "brightness_reference": brightness_reference,
            "scientific_mask": scientific_mask,
            "sky_area_weights": temporal_reference._create_sky_area_weights(geometry, scientific_mask),
            "geometry": geometry,
            "moon_angular_model": moon_angular_model,
            "angular_azimuth_grid": azimuth_grid,
            "angular_altitude_grid": altitude_grid,
            "color_models": color_models,
        })
        logger.info(
            "Nubes: calibraciones cargadas para %s (brillo=%s, temporal=%s, R/B=%s).",
            night_id,
            config.CLOUD_METHOD_BRIGHTNESS_ENABLED,
            config.CLOUD_METHOD_TEMPORAL_ENABLED,
            config.CLOUD_METHOD_RB_ENABLED,
        )
    except Exception:
        state["brightness_reference"] = None
        logger.exception("No se pudo preparar el detector R/B global de nubes")
    return state["brightness_reference"] is not None


def calculate_cloud_cover(image_path, products_dir, state, logger, timestamp=None):
    """Calcular la cobertura mediante el algoritmo definitivo de produccion."""
    empty_result = {
        "cobertura_nubes_pixeles_pct": None,
        "cobertura_nubes_area_cielo_pct": None,
    }
    if (
        not config.CLOUD_COVER_ENABLED
        or state["brightness_reference"] is None
        or timestamp is None
    ):
        return empty_result

    try:
        processed = temporal_reference._preprocess_image(Path(image_path), state["scientific_mask"])
        if processed is None:
            logger.warning("Nubes R/B global: imagen no valida %s", image_path)
            return empty_result
        image_small, current_gray = processed
        scientific_mask = state["scientific_mask"]
        moon = _moon_metadata(timestamp, state["geometry"])
        expected_gray = _expected_clear_sky(
            state["brightness_reference"],
            state["moon_angular_model"],
            moon,
            state["angular_azimuth_grid"],
            state["angular_altitude_grid"],
            scientific_mask,
        )
        expected_color = _expected_color_sky(
            state["color_models"],
            state["moon_angular_model"],
            moon,
            state["angular_azimuth_grid"],
            state["angular_altitude_grid"],
            scientific_mask,
        )
        brightness_residual = current_gray.astype(np.int16) - expected_gray.astype(np.int16)
        brightness_residual[scientific_mask == 0] = 0
        brightness_positive_mask = _clean_mask(
            np.where(
                brightness_residual > config.CLOUD_COVER_BRIGHTNESS_DELTA_THRESHOLD,
                255,
                0,
            ).astype(np.uint8),
            scientific_mask,
        )
        attenuation_mask = _clean_mask(
            np.where(
                brightness_residual < -config.CLOUD_COVER_NEGATIVE_BRIGHTNESS_DELTA_THRESHOLD,
                255,
                0,
            ).astype(np.uint8),
            scientific_mask,
        )
        brightness_mask = cv2.bitwise_or(brightness_positive_mask, attenuation_mask)
        if not config.CLOUD_METHOD_BRIGHTNESS_ENABLED:
            brightness_positive_mask.fill(0)
            attenuation_mask.fill(0)
            brightness_mask.fill(0)

        temporal_residual = np.zeros_like(current_gray, dtype=np.int16)
        temporal_mask = np.zeros_like(current_gray, dtype=np.uint8)
        current_temporal_gray = None
        if config.CLOUD_METHOD_TEMPORAL_ENABLED:
            current_temporal_gray = _temporal_gray(
                current_gray,
                timestamp,
                state["geometry"],
                state["moon_angular_model"],
                state["angular_azimuth_grid"],
                state["angular_altitude_grid"],
                scientific_mask,
            )
            previous_temporal_gray = state["previous_temporal_gray"]
            if previous_temporal_gray is None:
                state["previous_temporal_gray"] = current_temporal_gray.copy()
                logger.info("Nubes: primera imagen nocturna usada como referencia temporal.")
                # Con el método temporal activo se conserva el comportamiento
                # original: la primera captura solo inicializa la referencia.
                return empty_result
            else:
                temporal_residual = (
                    current_temporal_gray.astype(np.int16)
                    - previous_temporal_gray.astype(np.int16)
                )
                temporal_residual[scientific_mask == 0] = 0
                temporal_mask = _clean_mask(
                    np.where(
                        temporal_residual > config.CLOUD_COVER_TEMPORAL_DELTA_THRESHOLD,
                        255,
                        0,
                    ).astype(np.uint8),
                    scientific_mask,
                )

        current_color = cv2.GaussianBlur(
            image_small,
            (config.CLOUD_RB_GLOBAL_COLOR_BLUR_KERNEL, config.CLOUD_RB_GLOBAL_COLOR_BLUR_KERNEL),
            0,
        ).astype(np.float32)
        current_blue, current_green, current_red = cv2.split(current_color)
        expected_blue, expected_green, expected_red = cv2.split(expected_color.astype(np.float32))
        current_signal = current_blue + current_green + current_red
        expected_signal = expected_blue + expected_green + expected_red
        actual_ratio = np.divide(current_red, current_blue, out=np.zeros_like(current_red), where=current_blue > 0.0)
        expected_ratio = np.divide(expected_red, expected_blue, out=np.zeros_like(expected_red), where=expected_blue > 0.0)
        ratio_metric = np.divide(actual_ratio, expected_ratio, out=np.zeros_like(actual_ratio), where=expected_ratio > 0.0)
        ratio_pixels = (
            (ratio_metric > config.CLOUD_RB_GLOBAL_COLOR_RATIO_THRESHOLD)
            & (current_signal >= config.CLOUD_RB_GLOBAL_COLOR_SIGNAL_MIN)
            & (expected_signal >= config.CLOUD_RB_GLOBAL_COLOR_SIGNAL_MIN)
            & (current_blue >= 10.0)
            & (expected_blue >= 10.0)
        )
        color_mask = _clean_mask(np.where(ratio_pixels, 255, 0).astype(np.uint8), scientific_mask)
        if not config.CLOUD_METHOD_RB_ENABLED:
            color_mask.fill(0)

        base_hybrid_mask = cv2.bitwise_or(brightness_mask, temporal_mask)
        cloud_mask = cv2.bitwise_or(base_hybrid_mask, color_mask)
        cloud_mask[scientific_mask == 0] = 0
        valid = scientific_mask > 0
        valid_pixels = int(np.count_nonzero(valid))
        cloud_pixels = int(np.count_nonzero(cloud_mask[valid]))
        pixel_percent = 100.0 * cloud_pixels / valid_pixels if valid_pixels else 0.0
        valid_sky_area = float(np.sum(state["sky_area_weights"]))
        cloud_sky_area = float(np.sum(state["sky_area_weights"][cloud_mask == 255]))
        sky_area_percent = 100.0 * cloud_sky_area / valid_sky_area if valid_sky_area else 0.0

        if config.BRIGHTNESS_MAP_ENABLED:
            try:
                _save_brightness_cloud_mask(image_path, cloud_mask, timestamp)
            except Exception:
                # Un fallo auxiliar no puede detener adquisición, sensores ni CSV.
                logger.exception("Nubes R/B global: no se pudo guardar la máscara para brillo")

        if config.DEBUG_NUBES:
            try:
                solar_altitude = float(get_solar_altitude(timestamp))
            except Exception:
                solar_altitude = None
                logger.warning("Nubes R/B global: no se pudo calcular la altura solar del debug")
            try:
                _save_debug(
                    image_small,
                    expected_gray,
                    scientific_mask,
                    brightness_residual,
                    ratio_metric,
                    brightness_positive_mask,
                    attenuation_mask,
                    temporal_mask,
                    color_mask,
                    cloud_mask,
                    Path(products_dir),
                    Path(image_path).name,
                    pixel_percent,
                    sky_area_percent,
                    moon,
                    solar_altitude,
                )
            except Exception:
                # El CSV y la deteccion no deben perderse por un problema al
                # escribir productos auxiliares de depuracion.
                logger.exception("Nubes R/B global: no se pudo guardar el debug")

        if current_temporal_gray is not None:
            state["previous_temporal_gray"] = current_temporal_gray.copy()
        return {
            "cobertura_nubes_pixeles_pct": round(pixel_percent, 3),
            "cobertura_nubes_area_cielo_pct": round(sky_area_percent, 3),
        }
    except Exception:
        logger.exception("No se pudo calcular la cobertura R/B global para %s", image_path)
        return empty_result
