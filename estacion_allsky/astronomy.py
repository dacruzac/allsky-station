import math
import warnings
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

try:
    from astral import Observer
    from astral.sun import elevation, sun

    ASTRAL_AVAILABLE = True
except ImportError:
    # La efeméride lunar usa Astropy y puede seguir disponible para los
    # productos científicos históricos aunque falte Astral en un entorno de
    # desarrollo. Las funciones de modo solar informan claramente de ello.
    ASTRAL_AVAILABLE = False

from app import config

try:
    import astropy.units as u
    from astropy.coordinates import AltAz, EarthLocation, get_body, get_sun
    from astropy.time import Time
    from astropy.utils import iers
    from astropy.utils.iers import IERSDegradedAccuracyWarning, IERSWarning

    ASTROPY_AVAILABLE = True
except ImportError:
    ASTROPY_AVAILABLE = False


if ASTROPY_AVAILABLE:
    # Se usan las tablas incluidas con Astropy: durante una observacion no se
    # debe depender de una descarga de Internet para obtener la efemeride.
    iers.conf.auto_download = False
    iers.conf.auto_max_age = None
    iers.conf.iers_degraded_accuracy = "warn"
    warnings.filterwarnings("ignore", category=IERSWarning)
    warnings.filterwarnings("ignore", category=IERSDegradedAccuracyWarning)
    warnings.filterwarnings(
        "ignore",
        message="Tried to get polar motions for times after IERS data is valid.*",
    )


def get_observer():
    """Return the Astral observer configured for the observatory."""
    if not ASTRAL_AVAILABLE:
        raise RuntimeError("astral es necesario para calcular el contexto solar")
    return Observer(
        latitude=config.LATITUDE,
        longitude=config.LONGITUDE,
        elevation=config.ELEVATION,
    )


def get_observation_mode(now=None):
    """Return DIA, CREPUSCULO, or NOCHE using the configured method."""
    return get_observation_context(now)["mode"]


def get_twilight_bounds(observation_date):
    """Return the configured morning and evening twilight bounds for a date."""
    tz = ZoneInfo(config.TIMEZONE)
    sun_times = sun(
        get_observer(),
        date=observation_date,
        tzinfo=tz,
        dawn_dusk_depression=config.TWILIGHT_DEPRESSION,
    )

    return {
        "morning_start": sun_times["dawn"]
        - timedelta(minutes=config.TWILIGHT_BEFORE_DAWN_MINUTES),
        "morning_end": sun_times["dawn"]
        + timedelta(minutes=config.TWILIGHT_AFTER_DAWN_MINUTES),
        "evening_start": sun_times["dusk"]
        - timedelta(minutes=config.TWILIGHT_BEFORE_DUSK_MINUTES),
        "evening_end": sun_times["dusk"]
        + timedelta(minutes=config.TWILIGHT_AFTER_DUSK_MINUTES),
    }


def get_observation_context(now=None):
    """Return observation mode plus twilight phase and progress."""
    tz = ZoneInfo(config.TIMEZONE)

    if now is None:
        now = datetime.now(tz)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=tz)
    else:
        now = now.astimezone(tz)

    if config.MODE_DEFINITION_METHOD == "solar_altitude":
        return get_solar_altitude_context(now)
    if config.MODE_DEFINITION_METHOD != "time":
        raise ValueError("MODE_DEFINITION_METHOD debe ser 'time' o 'solar_altitude'")

    return get_time_context(now)


def get_time_context(now):
    """Return the legacy context defined by time offsets from dawn and dusk."""
    twilight_bounds = get_twilight_bounds(now.date())
    morning_twilight_start = twilight_bounds["morning_start"]
    morning_twilight_end = twilight_bounds["morning_end"]
    evening_twilight_start = twilight_bounds["evening_start"]
    evening_twilight_end = twilight_bounds["evening_end"]

    if morning_twilight_start <= now < morning_twilight_end:
        return {
            "mode": config.MODE_TWILIGHT,
            "twilight_phase": config.TWILIGHT_PHASE_MORNING,
            "twilight_progress": calculate_progress(
                now,
                morning_twilight_start,
                morning_twilight_end,
            ),
        }

    if evening_twilight_start <= now < evening_twilight_end:
        return {
            "mode": config.MODE_TWILIGHT,
            "twilight_phase": config.TWILIGHT_PHASE_EVENING,
            "twilight_progress": calculate_progress(
                now,
                evening_twilight_start,
                evening_twilight_end,
            ),
        }

    if now < morning_twilight_start or now >= evening_twilight_end:
        return {
            "mode": config.MODE_NIGHT,
            "twilight_phase": None,
            "twilight_progress": None,
        }

    return {
        "mode": config.MODE_DAY,
        "twilight_phase": None,
        "twilight_progress": None,
    }


def get_solar_altitude(now):
    """Return the apparent solar altitude in degrees for the configured site."""
    if not ASTRAL_AVAILABLE:
        raise RuntimeError("astral es necesario para calcular la altura solar")
    return float(elevation(get_observer(), dateandtime=now))


def get_moon_context(now):
    """Devolver posicion y fraccion iluminada de la Luna para una captura.

    La fraccion se obtiene del angulo Sol-Luna: 0 % corresponde a luna nueva
    y 100 % a luna llena. Si Astropy no estuviera disponible, se devuelven
    valores nulos para que la adquisicion continue sin detenerse.
    """
    empty_context = {
        "azimuth_deg": None,
        "altitude_deg": None,
        "illuminated_fraction": None,
        "illuminated_fraction_pct": None,
    }
    if not ASTROPY_AVAILABLE or now is None:
        return empty_context

    tz = ZoneInfo(config.TIMEZONE)
    if now.tzinfo is None:
        now = now.replace(tzinfo=tz)
    else:
        now = now.astimezone(tz)

    location = EarthLocation.from_geodetic(
        config.LONGITUDE * u.deg,
        config.LATITUDE * u.deg,
        config.ELEVATION * u.m,
    )
    observation_time = Time(now)
    altaz_frame = AltAz(obstime=observation_time, location=location)
    moon_altaz = get_body("moon", observation_time, location=location).transform_to(
        altaz_frame
    )
    sun_altaz = get_sun(observation_time).transform_to(altaz_frame)

    # En Luna nueva Sol y Luna estan juntos (0 radianes); en Luna llena estan
    # opuestos (pi radianes). Esta relacion da la fraccion iluminada visible.
    elongation_rad = float(moon_altaz.separation(sun_altaz).rad)
    illuminated_fraction = 0.5 * (1.0 - math.cos(elongation_rad))
    illuminated_fraction = max(0.0, min(1.0, illuminated_fraction))
    return {
        "azimuth_deg": float(moon_altaz.az.deg),
        "altitude_deg": float(moon_altaz.alt.deg),
        "illuminated_fraction": illuminated_fraction,
        "illuminated_fraction_pct": illuminated_fraction * 100.0,
    }


def get_solar_altitude_context(now):
    """Classify modes from solar altitude and retain twilight camera progress."""
    twilight_altitude = float(config.TWILIGHT_SOLAR_ALTITUDE_DEG)
    night_altitude = float(config.NIGHT_SOLAR_ALTITUDE_DEG)
    if not night_altitude < twilight_altitude < 0:
        raise ValueError("Los umbrales solares deben cumplir NIGHT < TWILIGHT < 0")

    altitude = get_solar_altitude(now)
    if altitude <= night_altitude:
        return {
            "mode": config.MODE_NIGHT,
            "twilight_phase": None,
            "twilight_progress": None,
        }
    if altitude >= twilight_altitude:
        return {
            "mode": config.MODE_DAY,
            "twilight_phase": None,
            "twilight_progress": None,
        }

    # Dentro del intervalo crepuscular, la variación local de la altura indica
    # si el Sol está ascendiendo o descendiendo sin asumir una hora solar fija.
    before = get_solar_altitude(now - timedelta(minutes=1))
    after = get_solar_altitude(now + timedelta(minutes=1))
    span = twilight_altitude - night_altitude
    if after > before:
        phase = config.TWILIGHT_PHASE_MORNING
        progress = (altitude - night_altitude) / span
    else:
        phase = config.TWILIGHT_PHASE_EVENING
        progress = (twilight_altitude - altitude) / span

    return {
        "mode": config.MODE_TWILIGHT,
        "twilight_phase": phase,
        "twilight_progress": max(0.0, min(1.0, progress)),
    }


def calculate_progress(now, start, end):
    """Return a clamped 0-1 progress value between two datetimes."""
    total_seconds = (end - start).total_seconds()

    if total_seconds <= 0:
        return 1.0

    elapsed_seconds = (now - start).total_seconds()
    progress = elapsed_seconds / total_seconds
    return max(0.0, min(1.0, progress))
