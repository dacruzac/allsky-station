import logging
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import cv2
import numpy as np

from app import config


_fisheye_mask_warning_logged = False
_jpeg_quality_warning_logged = False


@contextmanager
def camera_control_lock():
    """Serialize all rpicam processes across observatory processes.

    rpicam-still and rpicam-vid both take exclusive ownership of the camera.
    ``flock`` is released by Linux even if a process dies, which makes this
    safer than a PID file for the Raspberry Pi deployment.  The development
    fallback keeps imports working on platforms without ``fcntl``.
    """
    config.LOCK_ROOT.mkdir(parents=True, exist_ok=True)
    lock_path = config.LOCK_ROOT / "camera.lock"
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        try:
            import fcntl
        except ImportError:
            # Windows is only a development environment for this project.
            yield
            return

        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def get_camera_settings(mode, twilight_phase=None, twilight_progress=None):
    """Return the rpicam-still settings for an acquisition mode."""
    if (
        mode == config.MODE_TWILIGHT
        and config.TWILIGHT_PROGRESSIVE_EXPOSURE
        and twilight_phase is not None
        and twilight_progress is not None
    ):
        return get_progressive_twilight_camera_settings(
            twilight_phase,
            twilight_progress,
        )

    return config.CAMERA_SETTINGS_BY_MODE.get(
        mode,
        config.DAY_CAMERA_SETTINGS,
    )


def interpolate(start, end, progress):
    """Linearly interpolate between two numeric values."""
    return float(start) + float(progress) * (float(end) - float(start))


def get_progressive_twilight_camera_settings(twilight_phase, twilight_progress):
    """Return interpolated camera settings for twilight acquisitions."""
    settings = dict(config.TWILIGHT_CAMERA_SETTINGS)
    progress = max(0.0, min(1.0, float(twilight_progress)))

    if twilight_phase == config.TWILIGHT_PHASE_MORNING:
        start_shutter = config.MORNING_TWILIGHT_START_SHUTTER_US
        end_shutter = config.MORNING_TWILIGHT_END_SHUTTER_US
        start_gain = config.MORNING_TWILIGHT_START_GAIN
        end_gain = config.MORNING_TWILIGHT_END_GAIN
    elif twilight_phase == config.TWILIGHT_PHASE_EVENING:
        start_shutter = config.EVENING_TWILIGHT_START_SHUTTER_US
        end_shutter = config.EVENING_TWILIGHT_END_SHUTTER_US
        start_gain = config.EVENING_TWILIGHT_START_GAIN
        end_gain = config.EVENING_TWILIGHT_END_GAIN
    else:
        return settings

    shutter = round(interpolate(start_shutter, end_shutter, progress))
    gain = round(interpolate(start_gain, end_gain, progress), 2)

    settings["--shutter"] = str(int(shutter))
    settings["--gain"] = f"{gain:.2f}".rstrip("0").rstrip(".")
    return settings


def get_capture_metadata(settings):
    """Return the configured gain and shutter time in seconds."""
    gain = settings.get("--gain", "auto")
    shutter_microseconds = settings.get("--shutter")

    if shutter_microseconds is None:
        shutter_seconds = "auto"
    else:
        shutter_seconds = round(float(shutter_microseconds) / 1_000_000, 6)

    return gain, shutter_seconds


def build_rpicam_command(output_path, settings):
    """Build the rpicam-still command for the requested output file."""
    command = [
        config.RPICAM_STILL_COMMAND,
        "-o",
        output_path,
    ]

    for option, value in settings.items():
        if value is None or value is False:
            continue

        command.append(option)
        if value is not True:
            command.append(str(value))

    return command


def capture_image(output_path, settings):
    """Capture an image and return the elapsed capture time in seconds."""
    command = build_rpicam_command(output_path, settings)
    start_time = time.time()

    with camera_control_lock():
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

    elapsed = round(time.time() - start_time, 3)

    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        raise RuntimeError(
            f"rpicam-still termino con codigo {result.returncode}: {stderr}"
        )

    process_image_after_capture(output_path, settings)

    return elapsed


def build_rpicam_video_command(
    output_path,
    *,
    width,
    height,
    fps,
    exposure_us,
    gain,
    duration_s,
):
    """Build the native rpicam-vid command for an experimental segment."""
    command = [
        config.RPICAM_VID_COMMAND,
        "--nopreview",
        "-o",
        str(output_path),
        "--width",
        str(width),
        "--height",
        str(height),
        "--framerate",
        str(fps),
        "--shutter",
        str(exposure_us),
        "--gain",
        str(gain),
        "--awb",
        str(config.METEOR_VIDEO_AWB),
        "--codec",
        config.METEOR_VIDEO_CODEC,
        "--timeout",
        str(max(1, round(float(duration_s) * 1000))),
    ]

    if config.METEOR_VIDEO_SENSOR_MODE:
        command.extend(["--mode", config.METEOR_VIDEO_SENSOR_MODE])

    # Un ROI se aplica en la cámara, antes de codificar; por defecto se deja
    # vacío para conservar todo el encuadre del modo de sensor seleccionado.
    if config.METEOR_VIDEO_ROI:
        command.extend(["--roi", config.METEOR_VIDEO_ROI])
    if config.METEOR_VIDEO_ROTATION % 360:
        command.extend(["--rotation", str(config.METEOR_VIDEO_ROTATION % 360)])

    if config.METEOR_VIDEO_CODEC == "libav":
        command.extend(["--libav-format", config.METEOR_VIDEO_CONTAINER])
    elif config.METEOR_VIDEO_CODEC == "h264":
        # Conserva cabeceras SPS/PPS en el flujo elemental para que ffmpeg
        # pueda cerrarlo como MP4 sin volver a codificarlo.
        command.append("--inline")

    return command


def record_meteor_video(
    output_path,
    *,
    width,
    height,
    fps,
    exposure_us,
    gain,
    duration_s,
):
    """Record one bounded video segment while exclusively owning the camera."""
    command = build_rpicam_video_command(
        output_path,
        width=width,
        height=height,
        fps=fps,
        exposure_us=exposure_us,
        gain=gain,
        duration_s=duration_s,
    )
    start_monotonic = time.monotonic()
    with camera_control_lock():
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            # The caller already reserves a margin before the scientific
            # capture.  Do not let an unresponsive video process consume it.
            timeout=max(
                float(duration_s)
                + float(config.METEOR_VIDEO_PROCESS_TIMEOUT_GRACE_SEC),
                3.0,
            ),
        )
    elapsed = time.monotonic() - start_monotonic
    if result.returncode != 0:
        diagnostic = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            f"rpicam-vid termino con codigo {result.returncode}: {diagnostic}"
        )
    return elapsed


def remux_h264_to_mp4(source_path, output_path, *, fps, timeout_s):
    """Put a native H.264 elementary stream into MP4 without re-encoding."""
    output_path = Path(output_path)
    temporary_path = output_path.with_suffix(".partial.mp4")
    command = [
        config.FFMPEG_COMMAND,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-r",
        str(fps),
        "-i",
        str(source_path),
        "-c:v",
        "copy",
        "-movflags",
        "+faststart",
        str(temporary_path),
    ]
    start_monotonic = time.monotonic()
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=max(float(timeout_s), 0.1),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ffmpeg excedio la reserva de cierre del fragmento") from exc

    elapsed = time.monotonic() - start_monotonic
    if result.returncode != 0:
        diagnostic = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"ffmpeg no pudo crear el MP4: {diagnostic}")
    temporary_path.replace(output_path)
    return elapsed


def process_image_after_capture(image_path, settings):
    """Apply configured post-processing and overwrite the captured image."""
    angle = float(config.IMAGE_ROTATION_DEGREES)
    mask_parameters = get_fisheye_mask_parameters()

    if not should_process_image(angle, mask_parameters):
        return

    image = cv2.imread(image_path)

    if image is None:
        raise RuntimeError(f"No se pudo leer {image_path} para procesar")

    processed = center_fisheye_if_configured(image, mask_parameters)
    processed = rotate_image_if_needed(processed, angle)
    processed = apply_final_fisheye_mask_if_configured(
        processed,
        mask_parameters,
    )
    processed = crop_to_fisheye_circle_if_configured(
        processed,
        mask_parameters,
    )

    jpeg_quality = get_processed_jpeg_quality(settings)
    write_parameters = [
        cv2.IMWRITE_JPEG_QUALITY,
        jpeg_quality,
    ]

    if not cv2.imwrite(image_path, processed, write_parameters):
        raise RuntimeError(f"No se pudo guardar la imagen procesada {image_path}")


def should_process_image(angle, mask_parameters):
    """Return True when any image post-processing step is enabled."""
    return angle != 0.0 or (
        mask_parameters is not None
        and (
            config.CENTER_FISHEYE_IMAGE
            or config.FISHEYE_MASK_ENABLED
            or config.CROP_TO_FISHEYE_CIRCLE
        )
    )


def get_processed_jpeg_quality(settings):
    """Return the JPEG quality to use when OpenCV rewrites an image."""
    global _jpeg_quality_warning_logged

    quality = settings.get("--quality")

    try:
        if quality is None:
            raise ValueError

        quality = int(quality)
    except (TypeError, ValueError):
        quality = int(config.PROCESSED_JPEG_QUALITY_FALLBACK)

        if not _jpeg_quality_warning_logged:
            logging.getLogger("observatorio").warning(
                "No se pudo obtener --quality para OpenCV; se usa "
                "PROCESSED_JPEG_QUALITY_FALLBACK=%s.",
                quality,
            )
            _jpeg_quality_warning_logged = True

    return max(0, min(100, quality))


def get_fisheye_mask_parameters():
    """Return fisheye mask parameters or None when they are incomplete."""
    global _fisheye_mask_warning_logged

    if not config.FISHEYE_MASK_ENABLED:
        return None

    values = (
        config.FISHEYE_MASK_CENTER_X,
        config.FISHEYE_MASK_CENTER_Y,
        config.FISHEYE_MASK_RADIUS,
    )

    if any(value is None for value in values):
        if not _fisheye_mask_warning_logged:
            logging.getLogger("observatorio").warning(
                "Mascara fisheye activada pero incompleta; se omite. "
                "Configura FISHEYE_MASK_CENTER_X, FISHEYE_MASK_CENTER_Y y "
                "FISHEYE_MASK_RADIUS."
            )
            _fisheye_mask_warning_logged = True
        return None

    center_x, center_y, radius = values
    return int(center_x), int(center_y), int(radius)


def get_frame_center(image):
    """Return the geometric center of an image frame."""
    height, width = image.shape[:2]
    return width / 2, height / 2


def center_fisheye_if_configured(image, mask_parameters):
    """Translate the fisheye disk to the geometric frame center."""
    if not config.CENTER_FISHEYE_IMAGE or mask_parameters is None:
        return image

    fisheye_center_x, fisheye_center_y, _radius = mask_parameters
    height, width = image.shape[:2]
    frame_center_x, frame_center_y = get_frame_center(image)
    dx = frame_center_x - fisheye_center_x
    dy = frame_center_y - fisheye_center_y
    translation_matrix = np.float32(
        [
            [1, 0, dx],
            [0, 1, dy],
        ]
    )

    return cv2.warpAffine(
        image,
        translation_matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )


def apply_final_fisheye_mask_if_configured(image, mask_parameters):
    """Apply the final circular fisheye mask around the frame center."""
    if not config.FISHEYE_MASK_ENABLED or mask_parameters is None:
        return image

    _center_x, _center_y, radius = mask_parameters
    height, width = image.shape[:2]
    frame_center_x, frame_center_y = get_frame_center(image)
    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.circle(
        mask,
        (int(round(frame_center_x)), int(round(frame_center_y))),
        radius,
        255,
        thickness=-1,
    )
    return cv2.bitwise_and(image, image, mask=mask)


def crop_to_fisheye_circle_if_configured(image, mask_parameters):
    """Crop to a centered square that contains the full fisheye circle."""
    if not config.CROP_TO_FISHEYE_CIRCLE or mask_parameters is None:
        return image

    _center_x, _center_y, radius = mask_parameters
    side = int(radius) * 2

    if side <= 0:
        return image

    height, width = image.shape[:2]
    frame_center_x, frame_center_y = get_frame_center(image)
    left = int(round(frame_center_x - radius))
    top = int(round(frame_center_y - radius))
    right = left + side
    bottom = top + side

    cropped = np.zeros((side, side, image.shape[2]), dtype=image.dtype)

    source_left = max(left, 0)
    source_top = max(top, 0)
    source_right = min(right, width)
    source_bottom = min(bottom, height)

    target_left = source_left - left
    target_top = source_top - top
    target_right = target_left + (source_right - source_left)
    target_bottom = target_top + (source_bottom - source_top)

    if source_right > source_left and source_bottom > source_top:
        cropped[target_top:target_bottom, target_left:target_right] = image[
            source_top:source_bottom,
            source_left:source_right,
        ]

    return cropped


def rotate_image_if_needed(image, angle):
    """Rotate an image when IMAGE_ROTATION_DEGREES is not zero."""
    if angle == 0.0:
        return image

    height, width = image.shape[:2]
    center = get_frame_center(image)
    rotation_matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(
        image,
        rotation_matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )
    return rotated


def calculate_mean_brightness(image_path):
    """Calculate the mean grayscale brightness of an image."""
    image = cv2.imread(image_path)

    if image is None:
        raise RuntimeError(f"No se pudo leer {image_path}")

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return round(float(gray.mean()), 2)


def save_image_debug(
    image_path,
    products_dir,
    timestamp,
    mode,
    capture_time,
    shutter_seconds,
    gain,
    awb,
    solar_altitude,
    logger,
    moon_altitude=None,
    moon_illumination_percent=None,
    cloud_coverage_percent=None,
):
    """Guardar una copia reducida con los parámetros usados en la captura."""
    try:
        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError(f"No se pudo leer la imagen para debug: {image_path}")
        debug_image = cv2.resize(
            image,
            (config.DEBUG_IMAGE_SIZE, config.DEBUG_IMAGE_SIZE),
            interpolation=cv2.INTER_AREA,
        )
        solar_text = (
            "Altura solar: N/D"
            if solar_altitude is None
            else f"Altura solar: {solar_altitude:.1f} deg"
        )
        moon_altitude_text = (
            "Altura lunar: N/D"
            if moon_altitude is None
            else f"Altura lunar: {moon_altitude:.1f} deg"
        )
        moon_phase_text = (
            "Luna iluminada: N/D"
            if moon_illumination_percent is None
            else f"Luna iluminada: {moon_illumination_percent:.1f} %"
        )
        cloud_coverage_text = (
            "Nubosidad (area de cielo): N/D"
            if cloud_coverage_percent is None
            else f"Nubosidad (area de cielo): {cloud_coverage_percent:.1f} %"
        )
        lines = [
            f"Tiempo de captura: {capture_time:.2f} s",
            f"Modo de captura: {mode}",
            f"Shutter: {shutter_seconds} s",
            f"Gain: {gain}",
            f"AWB: {awb}",
            solar_text,
            moon_altitude_text,
            moon_phase_text,
            cloud_coverage_text,
        ]
        for line_number, text in enumerate(lines):
            y = 34 + line_number * 28
            cv2.putText(
                debug_image,
                text,
                (12, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (0, 0, 0),
                3,
                cv2.LINE_AA,
            )
            cv2.putText(
                debug_image,
                text,
                (12, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

        output_dir = (
            Path(products_dir) / config.DEBUG_ROOT_FOLDER / config.DEBUG_IMAGES_FOLDER
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{Path(image_path).stem}_debug.jpg"
        if not cv2.imwrite(
            str(output_path), debug_image, [cv2.IMWRITE_JPEG_QUALITY, 92]
        ):
            raise RuntimeError(f"No se pudo guardar el debug de imagen: {output_path}")
    except Exception:
        logger.exception("No se pudo crear el debug de imagen para %s", image_path)
