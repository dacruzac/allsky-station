from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app import config
from .astronomy import get_moon_context, get_observation_context, get_solar_altitude
from .camera import (
    calculate_mean_brightness,
    capture_image,
    get_capture_metadata,
    get_camera_settings,
    save_image_debug,
)
from .cloud_hybrid_rb_global import (
    calculate_cloud_cover,
    create_cloud_cover_state,
    prepare_reference_for_night,
)
from .csv_logger import append_observation
from .meteor_video import AutomaticMeteorVideoController
from .solar_eclipse_video import SolarEclipseVideoController
from .sensors import configure_for_mode, initialize_sensors, read_all
from .utils import (
    get_image_paths,
    refresh_nightly_logging,
    setup_logging,
    validate_config,
    wait_until_next_cycle,
)


def run():
    """Run the continuous observatory acquisition loop."""
    logger = setup_logging()
    if not config.ENABLE_ACQUISITION:
        logger.info("Adquisición desactivada por configuración")
        return
    validate_config()

    logger.info("====================================")
    logger.info("Observatorio iniciado")
    logger.info("Esperando al siguiente ciclo de adquisicion")
    logger.info("====================================")

    sensor_state = initialize_sensors(logger)
    cloud_cover_state = create_cloud_cover_state()
    meteor_video_auto = AutomaticMeteorVideoController(logger)
    solar_eclipse_video = SolarEclipseVideoController(logger)
    previous_mode = None
    previous_twilight_phase = None
    wait_until_next_cycle()

    while True:
        timestamp = datetime.now(ZoneInfo(config.TIMEZONE))
        refresh_nightly_logging(logger, timestamp)

        try:
            observation_context = get_observation_context()
            mode = observation_context["mode"]
            twilight_phase = observation_context["twilight_phase"]
            twilight_progress = observation_context["twilight_progress"]
            image_path, relative_image_path = get_image_paths(timestamp)
            camera_settings = get_camera_settings(
                mode,
                twilight_phase=twilight_phase,
                twilight_progress=twilight_progress,
            )
            gain, shutter_seconds = get_capture_metadata(camera_settings)

            if previous_mode is None:
                logger.info("Modo inicial: %s", mode)
            elif mode != previous_mode:
                logger.info("Modo cambiado: %s -> %s", previous_mode, mode)

            configure_for_mode(sensor_state, mode, logger)

            if (
                mode == config.MODE_TWILIGHT
                and config.TWILIGHT_PROGRESSIVE_EXPOSURE
                and twilight_phase != previous_twilight_phase
            ):
                logger.info(
                    "Crepusculo progresivo %s activado",
                    twilight_phase,
                )

            # Preparar una sola referencia despejada al comenzar cada noche.
            prepare_reference_for_night(timestamp, mode, cloud_cover_state, logger)

            previous_mode = mode
            previous_twilight_phase = twilight_phase

            capture_time = capture_image(image_path, camera_settings)
            mean_brightness = calculate_mean_brightness(image_path)
            measurements = read_all(sensor_state, logger)

            # Estas efemerides quedan registradas en cada toma. No se usan para
            # clasificar el modo de captura y no deben impedir la adquisicion.
            try:
                solar_altitude = float(get_solar_altitude(timestamp))
            except Exception:
                solar_altitude = None
                logger.warning("No se pudo calcular la altura solar para el registro")
            try:
                moon_context = get_moon_context(timestamp)
            except Exception:
                moon_context = {}
                logger.warning(
                    "No se pudo calcular la efemeride lunar para el registro"
                )
            astronomical_data = {
                "altura_solar_deg": round(solar_altitude, 3)
                if solar_altitude is not None
                else None,
                "altura_lunar_deg": (
                    round(moon_context["altitude_deg"], 3)
                    if moon_context.get("altitude_deg") is not None
                    else None
                ),
                "fraccion_iluminada_luna_pct": (
                    round(moon_context["illuminated_fraction_pct"], 3)
                    if moon_context.get("illuminated_fraction_pct") is not None
                    else None
                ),
            }

            cloud_cover = (
                calculate_cloud_cover(
                    image_path,
                    Path(image_path).parent.parent / "productos",
                    cloud_cover_state,
                    logger,
                    timestamp=timestamp,
                )
                if mode == config.MODE_NIGHT
                else None
            )

            if config.DEBUG_IMAGENES:
                save_image_debug(
                    image_path,
                    Path(image_path).parent.parent / "productos",
                    timestamp,
                    mode,
                    capture_time,
                    shutter_seconds,
                    gain,
                    camera_settings.get("--awb", "N/D"),
                    solar_altitude,
                    logger,
                    moon_context.get("altitude_deg"),
                    moon_context.get("illuminated_fraction_pct"),
                    (cloud_cover or {}).get("cobertura_nubes_area_cielo_pct"),
                )

            append_observation(
                timestamp,
                mode,
                relative_image_path,
                gain,
                shutter_seconds,
                capture_time,
                mean_brightness,
                measurements,
                logger,
                cloud_cover,
                astronomical_data,
            )

            logger.info(
                "%s | modo=%s | tiempo_captura=%.1f | "
                "gain=%s | shutter_s=%s | "
                "brillo_medio=%.1f | Lux=%s | LightRaw=%s/%s | "
                "LightCfg=%s/%sms | LightStatus=%s | "
                "T_ext=%s C | HR_ext=%s%% | P_ext=%s hPa | "
                "T_int=%s C | HR_int=%s%% | P_int=%s hPa | "
                "cpu_temp=%s C | viento_medio=%s kt | racha_3s=%s kt",
                timestamp.strftime("%H:%M:%S"),
                mode,
                capture_time,
                gain,
                shutter_seconds,
                mean_brightness,
                "--" if measurements["lux"] is None else measurements["lux"],
                "--"
                if measurements["light_ch0"] is None
                else measurements["light_ch0"],
                "--"
                if measurements["light_ch1"] is None
                else measurements["light_ch1"],
                measurements["light_gain"] or "--",
                measurements["light_integration_ms"] or "--",
                measurements["light_status"],
                measurements["temperatura_ext"],
                measurements["humedad_ext"],
                measurements["presion_ext"],
                measurements["temperatura_int"],
                measurements["humedad_int"],
                measurements["presion_int"],
                measurements["cpu_temp"],
                measurements["wind_speed_kt"],
                measurements["wind_gust_kt"],
            )

            # Los vídeos reciben únicamente el tiempo libre tras completar el
            # trabajo científico. El evento puntual tiene prioridad durante su
            # ventana; fuera de ella no cambia el vídeo nocturno normal.
            eclipse_gap_owned = False
            try:
                eclipse_gap_owned = solar_eclipse_video.after_scientific_capture()
            except Exception:
                logger.exception(
                    "ECLIPSE_VIDEO | error aislado; la adquisicion cientifica "
                    "continuara en el siguiente ciclo"
                )
            try:
                # No se recalcula nubosidad aquí: consume exclusivamente
                # el resultado ya producido por la adquisición normal.
                if not eclipse_gap_owned:
                    meteor_video_auto.after_scientific_capture(
                        timestamp,
                        Path(image_path).parent.parent,
                        solar_altitude,
                        cloud_cover,
                        measurements.get("cpu_temp"),
                    )
            except Exception:
                logger.exception(
                    "METEOR_VIDEO_AUTO | error aislado; la adquisicion "
                    "cientifica continuara en el siguiente ciclo"
                )

        except Exception:
            logger.exception("Error en el ciclo de adquisicion")

        wait_until_next_cycle()


if __name__ == "__main__":
    run()
