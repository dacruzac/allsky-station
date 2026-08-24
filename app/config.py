"""Configuración de la estación All-Sky, sin secretos ni datos de un sitio."""

from __future__ import annotations

import os
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    """Leer un interruptor opcional de estación sin aceptar valores ambiguos."""
    raw_value = os.environ.get(name)
    if raw_value is None:
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "si", "sí"}:
        return True
    if normalized in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} debe ser true o false")


def _env_int(name: str, default: int) -> int:
    """Leer un entero opcional de estación con un mensaje de error claro."""
    raw_value = os.environ.get(name)
    if raw_value is None:
        return default
    try:
        return int(raw_value.strip())
    except ValueError as error:
        raise ValueError(f"{name} debe ser un número entero") from error


def _env_float(name: str, default: float) -> float:
    """Leer un decimal opcional de estación con un mensaje de error claro."""
    raw_value = os.environ.get(name)
    if raw_value is None:
        return default
    try:
        return float(raw_value.strip())
    except ValueError as error:
        raise ValueError(f"{name} debe ser un número decimal") from error


# Rutas principales. Sin un perfil explícito se utiliza la raíz del clon, de
# forma que una copia del repositorio no dependa del usuario ni del directorio
# empleados por el autor.
_SOURCE_PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = (
    Path(
        os.environ.get(
            "ESTACION_ALLSKY_PROJECT_ROOT", str(_SOURCE_PROJECT_ROOT)
        )
    )
    .expanduser()
    .resolve()
)
# Los datos persisten fuera del paquete para poder actualizar código sin tocar
# capturas ni productos. Cada instalación puede cambiarlo mediante el perfil.
OBSERVATIONS_ROOT = (
    Path(
        os.environ.get(
            "ESTACION_ALLSKY_OBSERVATIONS_ROOT",
            str(PROJECT_ROOT.parent / "observaciones"),
        )
    )
    .expanduser()
    .resolve()
)
CALIBRATION_ROOT = PROJECT_ROOT / "calibracion"
RUNTIME_ROOT = PROJECT_ROOT / "runtime"
LOG_ROOT = RUNTIME_ROOT / "logs"
LOCK_ROOT = RUNTIME_ROOT / "locks"
CACHE_ROOT = RUNTIME_ROOT / "cache"
TMP_ROOT = RUNTIME_ROOT / "tmp"
STATE_ROOT = RUNTIME_ROOT / "estado"
LOCAL_OBSERVATION_RETENTION_DAYS = _env_int(
    "ESTACION_ALLSKY_LOCAL_OBSERVATION_RETENTION_DAYS", 5
)
# Los resúmenes mensuales de brillo son pequeños, pero se depuran al cabo de
# algo más de un año, siempre tras una copia verificada en Drive.
MONTHLY_BRIGHTNESS_RETENTION_DAYS = _env_int(
    "ESTACION_ALLSKY_MONTHLY_BRIGHTNESS_RETENTION_DAYS", 400
)
RUNTIME_TRANSIENT_RETENTION_DAYS = _env_int(
    "ESTACION_ALLSKY_RUNTIME_TRANSIENT_RETENTION_DAYS", 7
)
# Las matrices horarias de brillo solo son necesarias hasta cerrar la noche y
# generar el mosaico final; este margen cubre una regeneración diferida.
BRIGHTNESS_MAP_CACHE_RETENTION_DAYS = _env_int(
    "ESTACION_ALLSKY_BRIGHTNESS_CACHE_RETENTION_DAYS", 2
)
LOG_DIR = str(LOG_ROOT)
LOG_FILE = str(LOG_ROOT / "adquisicion.log")
NIGHTLY_LOG_ENABLED = True
NIGHTLY_LOG_FILENAME_FORMAT = "adquisicion_{night}.log"
IMAGE_FILENAME_FORMAT = "%Y%m%d_%H%M%S"
MASK_DIR = str(CALIBRATION_ROOT / "mascaras")
SCIENCE_MASK_FILE = str(Path(MASK_DIR) / "science_mask.png")
NIGHTLY_SUMMARY_FILENAME = "summary.json"
ACTIVE_CALIBRATION_DIR = (
    Path(
        os.environ.get(
            "ESTACION_ALLSKY_ACTIVE_GEOMETRY_DIR",
            str(CALIBRATION_ROOT / "activa" / "geometria"),
        )
    )
    .expanduser()
    .resolve()
)

# Cobertura de nubes mediante modelos compilados y validados fuera de la Raspi.
# Los modelos dependen de calibraciones de la cámara y emplazamiento. Una
# instalación nueva los activa en su perfil solo después de desplegarlas.
CLOUD_COVER_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_CLOUD_COVER", False)
# Las tres evidencias son independientes y aditivas. Se activan por defecto
# para una estación que haya habilitado CLOUD_COVER; pueden aislarse durante
# validación o si un método no es fiable para una cámara concreta.
CLOUD_METHOD_BRIGHTNESS_ENABLED = _env_bool(
    "ESTACION_ALLSKY_ENABLE_CLOUD_BRIGHTNESS", True
)
CLOUD_METHOD_TEMPORAL_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_CLOUD_TEMPORAL", True)
CLOUD_METHOD_RB_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_CLOUD_RB", True)
CLOUD_COVER_IMAGE_SIZE = _env_int("ESTACION_ALLSKY_SCIENCE_IMAGE_SIZE_PX", 1000)
CLOUD_COVER_PROCESS_SIZE = 1000
CLOUD_COVER_MIN_ALTITUDE_DEG = _env_float("ESTACION_ALLSKY_SCIENCE_MIN_ALTITUDE_DEG", 15.0)
CLOUD_COVER_BLUR_KERNEL = _env_int("ESTACION_ALLSKY_CLOUD_BLUR_KERNEL", 11)
CLOUD_COVER_BRIGHTNESS_DELTA_THRESHOLD = _env_int(
    "ESTACION_ALLSKY_CLOUD_BRIGHTNESS_POSITIVE_THRESHOLD", 35
)
CLOUD_COVER_NEGATIVE_BRIGHTNESS_DELTA_THRESHOLD = _env_int(
    "ESTACION_ALLSKY_CLOUD_BRIGHTNESS_NEGATIVE_THRESHOLD", 35
)
CLOUD_COVER_TEMPORAL_DELTA_THRESHOLD = _env_int(
    "ESTACION_ALLSKY_CLOUD_TEMPORAL_THRESHOLD", 7
)
CLOUD_COVER_MORPH_KERNEL = _env_int("ESTACION_ALLSKY_CLOUD_MORPH_KERNEL", 3)
CLOUD_COVER_OVERLAY_ALPHA = 0.35

# Mapas horarios y resúmenes nocturnos de brillo instrumental relativo.
# Es una rama independiente: nunca añade campos al CSV de adquisición.
BRIGHTNESS_MAP_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_BRIGHTNESS_MAP", False)
BRIGHTNESS_MAP_WINDOW_MINUTES = 60
CLOUD_SAFETY_MARGIN_PX = 15
MIN_VALID_SAMPLES_PER_PIXEL = 3
MAX_INTERPOLABLE_HOLE_PIXELS = 3000
# Producto cientifico unico de brillo: se excluye siempre este radio angular
# alrededor de la Luna, incluso cuando el borde del radio alcanza h > 15 grados.
MOON_EXCLUSION_RADIUS_DEG = 30.0
MIN_GLOBAL_VALID_AREA_FRACTION = 0.80
MIN_REGIONAL_VALID_AREA_FRACTION = 0.70
BRIGHTNESS_MAP_MEDIAN_BLOCK_ROWS = 128
# Suavizado espacial del mapa medido tras la mediana temporal. Mantiene NaN en
# píxeles no evaluados: no es una interpolación de zonas sin datos.
BRIGHTNESS_MAP_SMOOTHING_SIGMA_PX = 10.0
# Una toma casi totalmente cubierta no aporta cielo util y se descarta antes
# de reservar memoria para la mediana de su ventana horaria.
BRIGHTNESS_MAP_MAX_CLOUD_FRACTION_PER_IMAGE = 0.90
# Rango fijo y comun para los mapas observado y con Luna excluida. Asi sus
# colores son directamente comparables en todas las horas y noches.
# Escala visual fija y común a todos los mapas de brillo, también los que se
# insertan en los informes. No afecta a las matrices ni a los índices CSV.
BRIGHTNESS_MAP_DISPLAY_MIN = 10.0
BRIGHTNESS_MAP_DISPLAY_MAX = 120.0
BRIGHTNESS_MAP_PRODUCTS_FOLDER = "brillo_nocturno"
# Cache interno: las mascaras y matrices de trabajo no son productos finales.
BRIGHTNESS_MAP_CACHE_ROOT = CACHE_ROOT / "brillo_nocturno"
BRIGHTNESS_MAP_DEBUG_FOLDER = "calculo_brillo"
# Productos de apoyo para validar el mapa de brillo. No alteran el mapa final.
BRIGHTNESS_MAP_DEBUG = _env_bool("ESTACION_ALLSKY_DEBUG_BRIGHTNESS_MAP", True)
BRIGHTNESS_MAP_LOCK_STALE_HOURS = 3

# Frecuencia espacial de nubosidad: porcentaje de capturas NOCHE en que cada
# píxel final fue clasificado como nube. Usa las máscaras ya producidas, por lo
# que no abre imágenes originales ni interfiere con la adquisición.
CLOUD_FREQUENCY_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_CLOUD_FREQUENCY", True)
CLOUD_FREQUENCY_PRODUCTS_FOLDER = "nubosidad_nocturna"
CLOUD_FREQUENCY_CACHE_ROOT = CACHE_ROOT / "nubosidad_nocturna"

# Metodo definitivo de produccion: hibrido brillo-temporal y razon R/B global
# relativa al cielo despejado esperado. Sus calibraciones son fijas y se cargan
# desde el propio proyecto para no depender de las carpetas de pruebas.
CLOUD_RB_GLOBAL_CALIBRATION_DIR = (
    CALIBRATION_ROOT / "activa" / "nubes_rb_global_angular"
)
CLOUD_RB_GLOBAL_BRIGHTNESS_REFERENCE_FILE = (
    CLOUD_RB_GLOBAL_CALIBRATION_DIR / "brillo" / "clear_brightness_reference.npy"
)
# Modelo lunar angular: cada píxel se evalúa por su separación angular real
# respecto a la Luna (no por su distancia dentro de un círculo en píxeles).
# El perfil y su escala con fase/altura se calibran fuera de producción.
CLOUD_RB_GLOBAL_MOON_MODEL_DIR = CLOUD_RB_GLOBAL_CALIBRATION_DIR / "luna_angular"
CLOUD_RB_GLOBAL_MOON_ANGULAR_METADATA_FILE = (
    CLOUD_RB_GLOBAL_MOON_MODEL_DIR / "metadata.json"
)
CLOUD_RB_GLOBAL_MOON_ANGULAR_MAX_SEPARATION_DEG = 150.0
CLOUD_RB_GLOBAL_COLOR_MODEL_ROOT = CLOUD_RB_GLOBAL_CALIBRATION_DIR / "canales_blur31"
CLOUD_RB_GLOBAL_COLOR_RATIO_THRESHOLD = _env_float(
    "ESTACION_ALLSKY_CLOUD_RB_RATIO_THRESHOLD", 1.60
)
CLOUD_RB_GLOBAL_COLOR_BLUR_KERNEL = _env_int("ESTACION_ALLSKY_CLOUD_RB_BLUR_KERNEL", 31)
CLOUD_RB_GLOBAL_COLOR_SIGNAL_MIN = _env_int("ESTACION_ALLSKY_CLOUD_RB_SIGNAL_MIN", 60)
# Correccion lunar obligatoria dentro del metodo hibrido. El modelo radial
# se crea y valida localmente; en la Raspi se carga para cada noche.
# El radio aplicado crece con la fraccion iluminada: una Luna mas llena afecta
# una zona mayor del cielo que una Luna creciente fina.
CLOUD_MOON_MODEL_RADIUS = 480
CLOUD_MOON_MIN_RADIUS = 260
CLOUD_MOON_MODEL_FEATHER_PIXELS = 60
CLOUD_MOON_ILLUMINATION_EXPONENT = 0.75
CLOUD_MOON_DISK_RADIUS = 12
CLOUD_MOON_DISK_ATTENUATION_THRESHOLD = 30
CLOUD_MOON_MODEL_FILE = (
    CALIBRATION_ROOT / "activa" / "modelo_lunar" / "moon_halo_model.npy"
)
CLOUD_MOON_MODEL_METADATA_FILE = (
    CALIBRATION_ROOT / "activa" / "modelo_lunar" / "moon_halo_model.json"
)

# Depuración opcional de cada captura. Se guardan dentro de la propia noche,
# en productos/debug, y no intervienen en el CSV ni en los productos normales.
DEBUG_IMAGENES = _env_bool("ESTACION_ALLSKY_DEBUG_IMAGES", True)
DEBUG_NUBES = _env_bool("ESTACION_ALLSKY_DEBUG_CLOUDS", True)
DEBUG_IMAGE_SIZE = _env_int("ESTACION_ALLSKY_DEBUG_IMAGE_SIZE", 1000)
DEBUG_ROOT_FOLDER = "debug"
DEBUG_IMAGES_FOLDER = "imagenes"
DEBUG_CLOUDS_FOLDER = "calculo_nubosidad"

# Interruptores independientes. Todos los ejecutables llamados por cron los
# consultan por sí mismos y terminan correctamente cuando están desactivados.
ENABLE_ACQUISITION = _env_bool("ESTACION_ALLSKY_ENABLE_ACQUISITION", True)
ENABLE_LOCAL_PRODUCTS = _env_bool("ESTACION_ALLSKY_ENABLE_LOCAL_PRODUCTS", True)
ENABLE_GDRIVE_BACKUP = _env_bool("ESTACION_ALLSKY_ENABLE_GDRIVE_BACKUP", False)

# Los valores específicos de cada instalación proceden del perfil privado
# ``configuracion/estacion-allsky.env`` dentro del paquete y excluido de Git.
TIMEZONE = os.environ.get("ESTACION_ALLSKY_TIMEZONE", "UTC")
TIMEZONE_LABEL = os.environ.get("ESTACION_ALLSKY_TIMEZONE_LABEL", TIMEZONE)
STATION_NAME = os.environ.get("ESTACION_ALLSKY_STATION_NAME", "Estación All-Sky").strip()
NIGHT_START_HOUR = int(os.environ.get("ESTACION_ALLSKY_NIGHT_START_HOUR", "18"))
OBSERVATION_FOLDER_START_HOUR = NIGHT_START_HOUR
LATITUDE = float(os.environ.get("ESTACION_ALLSKY_LATITUDE", "0"))
LONGITUDE = float(os.environ.get("ESTACION_ALLSKY_LONGITUDE", "0"))
ELEVATION = float(os.environ.get("ESTACION_ALLSKY_ELEVATION_M", "0"))
STATION_ALTITUDE_M = ELEVATION
# Cadencia de las capturas científicas. Debe dividir exactamente 1440 minutos.
ACQUISITION_INTERVAL_MINUTES = _env_int(
    "ESTACION_ALLSKY_ACQUISITION_INTERVAL_MINUTES", 2
)

# Almacenamiento y copia a Drive.
RCLONE_COMMAND = "rclone"
DRIVE_REMOTE = os.environ.get(
    "ESTACION_ALLSKY_DRIVE_REMOTE", "gdrive:allsky-observatory"
)
SYNC_LOCK_STALE_HOURS = 6
GDRIVE_TIMEOUT_SECONDS = 1800
GDRIVE_RETRIES = 2
GDRIVE_TRANSFERS = _env_int("ESTACION_ALLSKY_GDRIVE_TRANSFERS", 2)
GDRIVE_CHECKERS = _env_int("ESTACION_ALLSKY_GDRIVE_CHECKERS", 4)
GDRIVE_TPS_LIMIT = _env_float("ESTACION_ALLSKY_GDRIVE_TPS_LIMIT", 4.0)
GDRIVE_CONNECT_TIMEOUT_SECONDS = _env_int(
    "ESTACION_ALLSKY_GDRIVE_CONNECT_TIMEOUT_SECONDS", 30
)
GDRIVE_IO_TIMEOUT_SECONDS = _env_int("ESTACION_ALLSKY_GDRIVE_IO_TIMEOUT_SECONDS", 300)
GDRIVE_PREFLIGHT_TIMEOUT_SECONDS = _env_int(
    "ESTACION_ALLSKY_GDRIVE_PREFLIGHT_TIMEOUT_SECONDS", 300
)
# Una recuperación procesa pocas noches por ejecución. Cuando existe cola,
# ésta tiene prioridad sobre la copia provisional de la noche en curso.
GDRIVE_RECOVERY_MAX_NIGHTS_PER_RUN = _env_int(
    "ESTACION_ALLSKY_GDRIVE_RECOVERY_MAX_NIGHTS_PER_RUN", 1
)
GDRIVE_RECOVERY_TIMEOUT_SECONDS = _env_int(
    "ESTACION_ALLSKY_GDRIVE_RECOVERY_TIMEOUT_SECONDS", 12 * 3600
)
GDRIVE_RECOVERY_RETRIES = _env_int("ESTACION_ALLSKY_GDRIVE_RECOVERY_RETRIES", 0)
METEOR_DETECTION_RECOVERY_MAX_NIGHTS_PER_RUN = _env_int(
    "ESTACION_ALLSKY_METEOR_DETECTION_RECOVERY_MAX_NIGHTS_PER_RUN", 1
)

# Timelapses locales.
FFMPEG_COMMAND = "ffmpeg"
TIMELAPSE_FPS = 30
TIMELAPSE_CRF = 28
TIMELAPSE_PRESET = "slow"
TIMELAPSE_MAX_WIDTH = None
TIMELAPSE_VIDEO_CODEC = "libx264"
TIMELAPSE_PIXEL_FORMAT = "yuv420p"
TIMELAPSE_LOGLEVEL = "error"
TIMELAPSE_OVERWRITE_EXISTING = False
TIMELAPSE_INCLUDE_CURRENT_NIGHT = False
TIMELAPSE_MIN_IMAGES = 2
TIMELAPSE_LOCK_STALE_HOURS = 12
TIMELAPSE_TEMP_SUFFIX = ".tmp.mp4"
TIMELAPSE_IMAGE_EXTENSIONS = (".jpg", ".jpeg")
TIMELAPSE_FULL_DAY_FPS = 25
TIMELAPSE_FULL_DAY_CRF = 30
TIMELAPSE_FULL_DAY_PRESET = "medium"
TIMELAPSE_FULL_DAY_MAX_WIDTH = 1280
TIMELAPSE_FULL_DAY_GENERATION_HOUR = 20
# Por la tarde se revisan estos ciclos cerrados por si una tarea programada
# falló. Limitar la recuperación evita codificar una cola histórica completa.
PRODUCTS_RECOVERY_MAX_NIGHTS = 3
# La codificacion de video se limita a las franjas frescas. El cron inicia el
# timelapse NOCHE durante la manana y el ciclo completo a las 20:30.
VIDEO_ENCODING_MORNING_START_HOUR = 5
VIDEO_ENCODING_MORNING_END_HOUR = 9
VIDEO_ENCODING_EVENING_START_HOUR = 19

# Detector diferido de meteoros. No interviene en la adquisición ni en la
# cámara: analiza la noche recién terminada después del timelapse nocturno.
METEOR_DETECTION_ENABLED = _env_bool("ESTACION_ALLSKY_METEOR_DETECTION_ENABLED", False)
METEOR_DETECTION_FOLDER_NAME = "Candidatos_meteoros"
METEOR_DETECTION_MAX_CANDIDATES_PER_NIGHT = _env_int(
    "ESTACION_ALLSKY_METEOR_DETECTION_MAX_CANDIDATES", 0
)
METEOR_DETECTION_MAX_CLOUD_COVER_PERCENT = _env_float(
    "ESTACION_ALLSKY_METEOR_DETECTION_MAX_CLOUD_COVER_PERCENT", 80.0
)
METEOR_DETECTION_LOCK_STALE_HOURS = _env_float(
    "ESTACION_ALLSKY_METEOR_DETECTION_LOCK_STALE_HOURS", 12.0
)
METEOR_DETECTION_MAX_NEIGHBOR_GAP_SECONDS = 180
METEOR_DETECTION_LEGACY_EVENING_HOUR = 21
METEOR_DETECTION_LEGACY_MORNING_HOUR = 7
METEOR_DETECTION_WORK_SIZE = 1024
METEOR_DETECTION_SKY_RADIUS_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_DETECTION_SKY_RADIUS_FRACTION", 0.5
)
METEOR_DETECTION_TWILIGHT_SKY_RADIUS_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_DETECTION_TWILIGHT_SKY_RADIUS_FRACTION", 0.45
)
METEOR_DETECTION_DETAIL_BLUR_SIGMA = 4.0
METEOR_DETECTION_MIN_DETAIL_THRESHOLD = 12
METEOR_DETECTION_MIN_LINE_LENGTH = 6.0
METEOR_DETECTION_RIDGE_SIDE_OFFSET_PX = 3.0
METEOR_DETECTION_RIDGE_MIN_SUPPORT = 0.85
METEOR_DETECTION_RIDGE_MIN_TWO_SIDED_CONTRAST = 12.0
METEOR_DETECTION_RIDGE_MAX_SIDE_ASYMMETRY = 8.0
METEOR_DETECTION_RIDGE_MIN_INNER_CONTRAST = 4.0
METEOR_DETECTION_TEMPORAL_RIDGE_MIN_SUPPORT = 0.80
METEOR_DETECTION_MAX_DISTINCT_TRACES_PER_IMAGE = 4
METEOR_DETECTION_MAX_HOUGH_SEGMENTS = 250
METEOR_DETECTION_MAX_DETAIL_PIXELS = 1800
METEOR_DETECTION_LUNAR_EXCLUSION_ENABLED = _env_bool(
    "ESTACION_ALLSKY_METEOR_DETECTION_LUNAR_EXCLUSION_ENABLED", True
)
METEOR_DETECTION_LUNAR_BLUR_SIGMA = 12.0
METEOR_DETECTION_LUNAR_MIN_PEAK = 120
METEOR_DETECTION_LUNAR_RADIUS_PX = _env_int(
    "ESTACION_ALLSKY_METEOR_DETECTION_LUNAR_RADIUS_PX", 260
)

# Modos y crepúsculo.
MODE_DAY = "DIA"
MODE_TWILIGHT = "CREPUSCULO"
MODE_NIGHT = "NOCHE"
# Selección del modo de adquisición. Valores admitidos: ``"time"`` para
# conservar las ventanas relativas a dawn/dusk o ``"solar_altitude"`` para
# usar directamente la altura del Sol.
MODE_DEFINITION_METHOD = "solar_altitude"

# Umbrales usados cuando MODE_DEFINITION_METHOD == "solar_altitude". El
# crepúsculo se produce entre ambos: al anochecer de -5° a -15° y al amanecer
# en el sentido contrario. Los límites pertenecen al modo adyacente: -5° es
# DIA y -15° es NOCHE.
TWILIGHT_SOLAR_ALTITUDE_DEG = -5
NIGHT_SOLAR_ALTITUDE_DEG = -15.0

# Parámetros usados únicamente cuando MODE_DEFINITION_METHOD == "time".
TWILIGHT_DEPRESSION = 6
TWILIGHT_BEFORE_DAWN_MINUTES = 30
TWILIGHT_AFTER_DAWN_MINUTES = 10
TWILIGHT_BEFORE_DUSK_MINUTES = 10
TWILIGHT_AFTER_DUSK_MINUTES = 30
TWILIGHT_PHASE_MORNING = "morning"
TWILIGHT_PHASE_EVENING = "evening"
TWILIGHT_PROGRESSIVE_EXPOSURE = True

# Cámara: valores iniciales conservadores que cada instalación debe validar.
RPICAM_STILL_COMMAND = "rpicam-still"
DAY_JPEG_QUALITY = str(_env_int("ESTACION_ALLSKY_DAY_JPEG_QUALITY", 80))
TWILIGHT_JPEG_QUALITY = str(_env_int("ESTACION_ALLSKY_TWILIGHT_JPEG_QUALITY", 80))
NIGHT_JPEG_QUALITY = str(_env_int("ESTACION_ALLSKY_NIGHT_JPEG_QUALITY", 85))
DAY_AWB = os.environ.get("ESTACION_ALLSKY_DAY_AWB", "auto").strip() or "auto"
TWILIGHT_AWB = os.environ.get("ESTACION_ALLSKY_TWILIGHT_AWB", "auto").strip() or "auto"
NIGHT_AWB = os.environ.get("ESTACION_ALLSKY_NIGHT_AWB", "auto").strip() or "auto"
NIGHT_SHUTTER_US = _env_int("ESTACION_ALLSKY_NIGHT_SHUTTER_US", 4_000_000)
NIGHT_GAIN = _env_float("ESTACION_ALLSKY_NIGHT_GAIN", 4.0)
# Operación automática, independiente de la prueba limitada a diez minutos.
METEOR_VIDEO_ENABLED = _env_bool("ESTACION_ALLSKY_METEOR_VIDEO_ENABLED", False)
METEOR_VIDEO_MAX_SOLAR_ALTITUDE_DEG = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_MAX_SOLAR_ALTITUDE_DEG", -12.0
)
METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_MAX_CLOUD_COVER_PERCENT", 80.0
)
METEOR_VIDEO_CLOUD_COOLDOWN_MIN = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_CLOUD_COOLDOWN_MIN", 5
)
METEOR_VIDEO_FPS = _env_int("ESTACION_ALLSKY_METEOR_VIDEO_FPS", 2)
# 4:3 conserva el campo completo de un sensor 4:3 y evita el recorte 16:9.
METEOR_VIDEO_WIDTH = _env_int("ESTACION_ALLSKY_METEOR_VIDEO_WIDTH", 1280)
METEOR_VIDEO_HEIGHT = _env_int("ESTACION_ALLSKY_METEOR_VIDEO_HEIGHT", 960)
# Vacío permite que rpicam-vid elija el modo. Cada cámara puede fijar después
# un modo 4:3 validado para evitar recortes del círculo fisheye.
METEOR_VIDEO_SENSOR_MODE = os.environ.get(
    "ESTACION_ALLSKY_METEOR_VIDEO_SENSOR_MODE", ""
).strip()
# Vacío = campo completo de la cámara. Un ROI puede provocar recorte adicional
# al aplicarse sobre el modo de vídeo, no sobre la foto científica completa.
METEOR_VIDEO_ROI = os.environ.get("ESTACION_ALLSKY_METEOR_VIDEO_ROI", "")
# rpicam admite 0 o 180 grados. El vídeo crudo se deja sin procesar.
METEOR_VIDEO_ROTATION = _env_int("ESTACION_ALLSKY_METEOR_VIDEO_ROTATION", 0)
METEOR_VIDEO_STOP_MARGIN_SEC = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_STOP_MARGIN_SEC", 3
)
# Reserva para cerrar el contenedor MP4 despues de que rpicam-vid ya haya
# liberado la camara. Se suma al margen anterior sin afectar a la foto.
METEOR_VIDEO_FINALIZE_RESERVE_SEC = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_FINALIZE_RESERVE_SEC", 6
)
METEOR_VIDEO_PROCESS_TIMEOUT_GRACE_SEC = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_PROCESS_TIMEOUT_GRACE_SEC", 2.0
)
METEOR_VIDEO_GAIN = _env_float("ESTACION_ALLSKY_METEOR_VIDEO_GAIN", 8.0)
METEOR_VIDEO_MIN_SEGMENT_SEC = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_MIN_SEGMENT_SEC", 5
)
METEOR_VIDEO_AWB = os.environ.get("ESTACION_ALLSKY_METEOR_VIDEO_AWB", NIGHT_AWB)
RPICAM_VID_COMMAND = os.environ.get("ESTACION_ALLSKY_RPICAM_VID_COMMAND", "rpicam-vid")
# Algunas instalaciones de rpicam-vid no se compilan con libav. H.264 es el
# codec nativo compatible; ffmpeg lo remultiplexa despues a MP4 sin recodificar.
METEOR_VIDEO_CODEC = os.environ.get("ESTACION_ALLSKY_METEOR_VIDEO_CODEC", "h264")
METEOR_VIDEO_CONTAINER = "mp4"
METEOR_VIDEO_OPERATION_ROOT_NAME = "videos"
METEOR_VIDEO_LEGACY_ROOT_NAMES = ("videos_meteoros",)
METEOR_VIDEO_DIAGNOSTIC_FILENAME = "diagnostico_videos.csv"

# Evento puntual de vídeo con intervalo absoluto. Este controlador solo ocupa
# el intervalo libre posterior a cada foto normal y se desactiva por fecha,
# aunque el interruptor permanezca activo en el perfil.
SOLAR_ECLIPSE_VIDEO_ENABLED = _env_bool(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_ENABLED", False
)
SOLAR_ECLIPSE_VIDEO_START = os.environ.get(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_START",
    "2030-01-01T18:00:00+00:00",
)
SOLAR_ECLIPSE_VIDEO_END = os.environ.get(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_END",
    "2030-01-01T19:00:00+00:00",
)
SOLAR_ECLIPSE_MAXIMUM = os.environ.get(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_MAXIMUM", ""
).strip()
SOLAR_ECLIPSE_VIDEO_FPS = _env_int(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_FPS", 2
)
SOLAR_ECLIPSE_VIDEO_WIDTH = _env_int(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_WIDTH", 1280
)
SOLAR_ECLIPSE_VIDEO_HEIGHT = _env_int(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_HEIGHT", 960
)
SOLAR_ECLIPSE_VIDEO_SENSOR_MODE = os.environ.get(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_SENSOR_MODE", ""
).strip()
SOLAR_ECLIPSE_VIDEO_BITRATE = _env_int(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_BITRATE", 2_000_000
)
SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB = _env_float(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_MIN_FREE_GB", 3.0
)
SOLAR_ECLIPSE_VIDEO_AWB = os.environ.get(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_AWB", "daylight"
)
SOLAR_ECLIPSE_VIDEO_EV = _env_float(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_EV", -0.5
)
SOLAR_ECLIPSE_VIDEO_ROOT_NAME = os.environ.get(
    "ESTACION_ALLSKY_SOLAR_ECLIPSE_VIDEO_ROOT_NAME", "evento_video_programado"
).strip()
SOLAR_ECLIPSE_VIDEO_DIAGNOSTIC_FILENAME = "diagnostico_eclipse.csv"
# Detector diferido de trazas en los vídeos crudos. No excluye la Luna; recorta
# y gira los candidatos sin modificar los MP4 originales.
METEOR_VIDEO_DETECTION_ENABLED = _env_bool(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_ENABLED", False
)
METEOR_VIDEO_DETECTION_WORK_WIDTH = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_WORK_WIDTH", 320
)
METEOR_VIDEO_DETECTION_FRAME_STRIDE = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_FRAME_STRIDE", 1
)
METEOR_VIDEO_DETECTION_MIN_EXCESS = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MIN_EXCESS", 10
)
METEOR_VIDEO_DETECTION_MAD_SIGMA = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MAD_SIGMA", 4.0
)
METEOR_VIDEO_DETECTION_MIN_LINE_LENGTH = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MIN_LINE_LENGTH", 10
)
METEOR_VIDEO_DETECTION_MIN_SUPPORT = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MIN_SUPPORT", 0.35
)
METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_SUPPORT = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_SUPPORT", 0.45
)
METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_MEAN_RATIO = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MIN_TWO_SIDED_MEAN_RATIO", 0.70
)
METEOR_VIDEO_DETECTION_MAX_LINE_WIDTH = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MAX_LINE_WIDTH", 8.0
)
METEOR_VIDEO_DETECTION_MAX_ACTIVE_PIXELS = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MAX_ACTIVE_PIXELS", 2600
)
METEOR_VIDEO_DETECTION_MAX_COMPONENT_AREA = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MAX_COMPONENT_AREA", 260
)
METEOR_VIDEO_DETECTION_MAX_HOUGH_SEGMENTS = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MAX_HOUGH_SEGMENTS", 100
)
METEOR_VIDEO_DETECTION_SLOW_MIN_EXCESS = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_EXCESS", 12
)
METEOR_VIDEO_DETECTION_SLOW_MIN_PATH_LENGTH = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_PATH_LENGTH", 12
)
METEOR_VIDEO_DETECTION_SLOW_MIN_CORRELATION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_CORRELATION", 0.85
)
METEOR_VIDEO_DETECTION_SLOW_MIN_TIME_SPAN_FRAMES = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_TIME_SPAN_FRAMES", 6
)
METEOR_VIDEO_DETECTION_SLOW_MIN_FRAMES_PER_PIXEL = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_FRAMES_PER_PIXEL", 0.15
)
METEOR_VIDEO_DETECTION_SLOW_MAX_FRAMES_PER_PIXEL = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MAX_FRAMES_PER_PIXEL", 4.0
)
METEOR_VIDEO_DETECTION_SLOW_MAX_LOCAL_AREA = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MAX_LOCAL_AREA", 4
)
METEOR_VIDEO_DETECTION_SLOW_MIN_SCORE = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_SCORE", 22.0
)
METEOR_VIDEO_DETECTION_SLOW_MIN_TRACK_STRENGTH_RATIO = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_TRACK_STRENGTH_RATIO", 1.04
)
METEOR_VIDEO_DETECTION_SLOW_MIN_MONOTONIC_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MIN_MONOTONIC_FRACTION", 0.55
)
METEOR_VIDEO_DETECTION_SLOW_MAX_CORRIDOR_DENSITY = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_MAX_CORRIDOR_DENSITY", 2.8
)
METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_SCORE = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_SCORE", 30.0
)
METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_CORRELATION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_CORRELATION", 0.97
)
METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_TRACK_STRENGTH_RATIO = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_TRACK_STRENGTH_RATIO",
    1.10,
)
METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_MONOTONIC_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_COHERENT_MIN_MONOTONIC_FRACTION", 0.80
)
METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_LOCAL_AREA = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_LOCAL_AREA", 8
)
METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_CORRIDOR_DENSITY = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_SLOW_COHERENT_MAX_CORRIDOR_DENSITY", 3.6
)
METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MASK_CENTER_X_FRACTION", 0.5
)
METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MASK_CENTER_Y_FRACTION", 0.5
)
METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MASK_RADIUS_FRACTION", 0.5
)
METEOR_VIDEO_DETECTION_MIN_ELEVATION_DEG = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_DETECTION_MIN_ELEVATION_DEG", 15.0
)
# Los videos completos se analizan sin transformar. Solo los candidatos se
# recortan temporal y espacialmente y se giran como la imagen cientifica.
METEOR_VIDEO_CANDIDATE_PROCESSING_ENABLED = _env_bool(
    "ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_PROCESSING_ENABLED", True
)
METEOR_VIDEO_CANDIDATE_PRE_MARGIN_SEC = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_PRE_MARGIN_SEC", 3.0
)
METEOR_VIDEO_CANDIDATE_POST_MARGIN_SEC = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_POST_MARGIN_SEC", 3.0
)
METEOR_VIDEO_CANDIDATE_FAST_EXTRA_PRE_MARGIN_SEC = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_FAST_EXTRA_PRE_MARGIN_SEC", 7.0
)
METEOR_VIDEO_CANDIDATE_FAST_EXTRA_POST_MARGIN_SEC = _env_float(
    "ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_FAST_EXTRA_POST_MARGIN_SEC", 7.0
)
METEOR_VIDEO_CANDIDATE_CRF = _env_int("ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_CRF", 23)
METEOR_VIDEO_CANDIDATE_PRESET = (
    os.environ.get("ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_PRESET", "veryfast").strip()
    or "veryfast"
)
METEOR_VIDEO_CANDIDATE_PROCESSING_TIMEOUT_SEC = _env_int(
    "ESTACION_ALLSKY_METEOR_VIDEO_CANDIDATE_PROCESSING_TIMEOUT_SEC", 300
)
IMAGE_ROTATION_DEGREES = _env_float("ESTACION_ALLSKY_IMAGE_ROTATION_DEGREES", 0.0)
CENTER_FISHEYE_IMAGE = _env_bool("ESTACION_ALLSKY_CENTER_FISHEYE_IMAGE", True)
CROP_TO_FISHEYE_CIRCLE = _env_bool("ESTACION_ALLSKY_CROP_TO_FISHEYE_CIRCLE", True)
PROCESSED_JPEG_QUALITY_FALLBACK = 85
FISHEYE_MASK_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_FISHEYE_MASK", False)
FISHEYE_MASK_CENTER_X = int(
    os.environ.get("ESTACION_ALLSKY_FISHEYE_MASK_CENTER_X", "0")
)
FISHEYE_MASK_CENTER_Y = int(
    os.environ.get("ESTACION_ALLSKY_FISHEYE_MASK_CENTER_Y", "0")
)
FISHEYE_MASK_RADIUS = int(os.environ.get("ESTACION_ALLSKY_FISHEYE_MASK_RADIUS", "0"))
DAY_CAMERA_SETTINGS = {
    "--timeout": "500",
    "--awb": DAY_AWB,
    "--quality": DAY_JPEG_QUALITY,
}
NIGHT_CAMERA_SETTINGS = {
    "--timeout": "500",
    "--shutter": str(NIGHT_SHUTTER_US),
    "--gain": f"{NIGHT_GAIN:g}",
    "--awb": NIGHT_AWB,
    "--quality": NIGHT_JPEG_QUALITY,
}
TWILIGHT_CAMERA_SETTINGS = {
    "--timeout": "500",
    "--shutter": str(_env_int("ESTACION_ALLSKY_TWILIGHT_SHUTTER_US", 2_000_000)),
    "--gain": f"{_env_float('ESTACION_ALLSKY_TWILIGHT_GAIN', 2.0):g}",
    "--awb": TWILIGHT_AWB,
    "--quality": TWILIGHT_JPEG_QUALITY,
}
MORNING_TWILIGHT_START_SHUTTER_US = _env_int("ESTACION_ALLSKY_MORNING_TWILIGHT_START_SHUTTER_US", 3_000_000)
MORNING_TWILIGHT_END_SHUTTER_US = _env_int("ESTACION_ALLSKY_MORNING_TWILIGHT_END_SHUTTER_US", 100_000)
MORNING_TWILIGHT_START_GAIN = _env_float("ESTACION_ALLSKY_MORNING_TWILIGHT_START_GAIN", 4.0)
MORNING_TWILIGHT_END_GAIN = _env_float("ESTACION_ALLSKY_MORNING_TWILIGHT_END_GAIN", 1.0)
EVENING_TWILIGHT_START_SHUTTER_US = _env_int("ESTACION_ALLSKY_EVENING_TWILIGHT_START_SHUTTER_US", 100_000)
EVENING_TWILIGHT_END_SHUTTER_US = _env_int("ESTACION_ALLSKY_EVENING_TWILIGHT_END_SHUTTER_US", 3_000_000)
EVENING_TWILIGHT_START_GAIN = _env_float("ESTACION_ALLSKY_EVENING_TWILIGHT_START_GAIN", 1.0)
EVENING_TWILIGHT_END_GAIN = _env_float("ESTACION_ALLSKY_EVENING_TWILIGHT_END_GAIN", 4.0)
CAMERA_SETTINGS_BY_MODE = {
    MODE_DAY: DAY_CAMERA_SETTINGS,
    MODE_TWILIGHT: TWILIGHT_CAMERA_SETTINGS,
    MODE_NIGHT: NIGHT_CAMERA_SETTINGS,
}
AVAILABLE_CAMERA_PARAMETERS = {
    "--quality": "JPEG quality",
    "--rotation": "Image rotation",
    "--denoise": "Denoise mode",
    "--brightness": "Manual brightness",
    "--contrast": "Manual contrast",
    "--saturation": "Manual saturation",
    "--sharpness": "Manual sharpness",
    "--ev": "Exposure compensation",
    "--metering": "Metering mode",
    "--exposure": "Exposure mode",
}

# Sensores y registro CSV; los nombres de las columnas se preservan.
ENABLE_BME280_EXTERNAL = _env_bool("ESTACION_ALLSKY_ENABLE_BME280_EXTERNAL", False)
ENABLE_BME280_INTERNAL = _env_bool("ESTACION_ALLSKY_ENABLE_BME280_INTERNAL", False)
ENABLE_TSL2591 = _env_bool("ESTACION_ALLSKY_ENABLE_TSL2591", False)
ENABLE_CPU_TEMPERATURE = _env_bool("ESTACION_ALLSKY_ENABLE_CPU_TEMPERATURE", True)
BME_BUS = 1
BME_ADDRESS_EXT = 0x76
BME_ADDRESS_INT = 0x77
SENSOR_ERROR_VALUE = -999
LIGHT_ERROR_VALUE = -1
WIND_SENSOR_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_WIND", False)
WIND_ERROR_VALUE = -999
ANEMOMETER_ENABLED = _env_bool("ESTACION_ALLSKY_ENABLE_ANEMOMETER", False)
ANEMOMETER_GPIO_PIN = _env_int("ESTACION_ALLSKY_ANEMOMETER_GPIO_PIN", 17)
# El callback GPIO cuenta solo el flanco de cierre. La unidad instalada se ha
# comprobado manualmente: diez vueltas lentas producen veinte cierres reales.
ANEMOMETER_PULSES_PER_REVOLUTION = _env_int(
    "ESTACION_ALLSKY_ANEMOMETER_PULSES_PER_REVOLUTION", 2
)
# Velocidad del aire (m/s) correspondiente a una vuelta mecanica por segundo.
ANEMOMETER_CALIBRATION_FACTOR = _env_float(
    "ESTACION_ALLSKY_ANEMOMETER_MPS_PER_REVOLUTION_HZ", 2.4 / 3.6
)
ANEMOMETER_GUST_WINDOW_SECONDS = _env_float(
    "ESTACION_ALLSKY_ANEMOMETER_GUST_WINDOW_SECONDS", 3.0
)
ANEMOMETER_DEBOUNCE_MS = _env_float("ESTACION_ALLSKY_ANEMOMETER_DEBOUNCE_MS", 3.0)
WIND_VANE_ENABLED = False
WIND_VANE_ADC_TYPE = "ADS1115"
WIND_VANE_ADS1115_I2C_ADDRESS = 0x48
WIND_VANE_ADS1115_CHANNEL = 0
WIND_VANE_ADS1115_GAIN = 1
WIND_VANE_CALIBRATION_TABLE = {}
WIND_DIRECTION_ERROR_VALUE = -999
WIND_DIRECTION_UNKNOWN = "UNKNOWN"
CPU_TEMPERATURE_COMMAND = ["vcgencmd", "measure_temp"]
LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s | %(levelname)s | %(message)s"
REPEATED_WARNING_COOLDOWN_MINUTES = 60
CSV_HEADER = [
    "timestamp",
    "mode",
    "imagen",
    "gain",
    "shutter_s",
    "tiempo_captura",
    "brillo_medio",
    "lux",
    "light_ch0",
    "light_ch1",
    "light_gain",
    "light_integration_ms",
    "light_status",
    "temperatura_ext",
    "humedad_ext",
    "presion_ext",
    "pressure_sea_level_hpa",
    "temperatura_int",
    "humedad_int",
    "presion_int",
    "cpu_temp",
    "wind_speed_kt",
    "wind_gust_kt",
    "wind_sample_seconds",
    "wind_pulse_count",
    "wind_direction_deg",
    "wind_direction_cardinal",
    "cobertura_nubes_pixeles_pct",
    "cobertura_nubes_area_cielo_pct",
    "altura_solar_deg",
    "altura_lunar_deg",
    "fraccion_iluminada_luna_pct",
]


def ensure_runtime_directories() -> None:
    """Create only ephemeral runtime directories.

    Acquisition creates an observation unit explicitly through ``ensure_night``.
    Calling an optional branch while it is disabled or while no data exist must
    never create an empty ``observaciones`` or ``calibracion`` tree.
    """
    for path in (
        RUNTIME_ROOT,
        LOG_ROOT,
        LOCK_ROOT,
        CACHE_ROOT,
        TMP_ROOT,
        STATE_ROOT,
    ):
        path.mkdir(parents=True, exist_ok=True)
