"""Genera productos nocturnos y de ciclo completo en momentos distintos."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.modules.candidatos import read_candidate_summary
from app.modules.graficas import generate_graphs
from app.modules.informe_pdf import create_pdf_report
from app.modules.limpieza_datos import read_original_csvs
from app.modules.logging_utils import exclusive_lock, get_logger
from app.modules.noches import (
    last_closed_night,
    list_nights,
    mark_closed_if_ready,
    night_id_for_datetime,
    night_window,
    paths_for_night,
    write_marker,
)
from app.modules.seleccion_imagen import (
    select_image_near_mean_cloud_coverage,
    select_image_near_timestamp,
)
from app.modules.estadisticas import summarize_group, summary_frame
from app.modules.timelapse import (
    ensure_nocturnal_timelapse,
    ensure_timelapses,
    observation_images,
)
from app.modules.vigilancia import calculate_night_surveillance
from estacion_allsky.brightness_products import (
    finalize_nightly_brightness,
    moon_exclusion_affects_night,
    read_nightly_summary,
)
from estacion_allsky.cloud_frequency_products import (
    finalize_nightly_cloud_frequency,
    read_nightly_cloud_frequency_summary,
)


SCOPE_NIGHT = "nocturno"
SCOPE_FULL_CYCLE = "ciclo_completo"


def _normalised_modes(data):
    if "mode" not in data.columns:
        return data.index.to_series().map(lambda _: "")
    return data["mode"].astype("string").str.strip().str.upper()


def _paths_for_scope(night_id: str, scope: str) -> tuple[Path, Path, Path]:
    products = paths_for_night(night_id).products
    prefix = "nocturno" if scope == SCOPE_NIGHT else "ciclo_completo"
    return (
        products / f"informe_{prefix}_{night_id}.pdf",
        products / f"resumen_{prefix}_{night_id}.csv",
        products / f"resumen_{prefix}_{night_id}.txt",
    )


def _summary_text(
    scope: str, summary: dict[str, object], used_csvs: list[str], incidents: list[str]
) -> str:
    heading = (
        "RESUMEN NOCTURNO" if scope == SCOPE_NIGHT else "RESUMEN DE CICLO COMPLETO"
    )
    lines = [heading, ""]
    lines.extend(
        f"{key}: {value if value is not None else 'no disponible'}"
        for key, value in summary.items()
    )
    lines.extend(
        ["", "CSV originales utilizados:", *[f"- {path}" for path in used_csvs]]
    )
    lines.extend(
        [
            "",
            "Incidencias:",
            *([f"- {item}" for item in incidents] if incidents else ["- ninguna"]),
        ]
    )
    return "\n".join(lines) + "\n"


def _scope_data(data, scope: str):
    if scope == SCOPE_NIGHT:
        return data.loc[_normalised_modes(data) == config.MODE_NIGHT].copy()
    return data


def _night_mode_finished(data) -> bool:
    modes = _normalised_modes(data)
    return bool(
        (modes == config.MODE_NIGHT).any()
        and not modes.empty
        and modes.iloc[-1] != config.MODE_NIGHT
    )


def _fixed_image_target(night_id: str, scope: str):
    cycle_start, _ = night_window(night_id)
    cycle_start = cycle_start.replace(tzinfo=None)
    return cycle_start + (timedelta(hours=7) if scope == SCOPE_NIGHT else timedelta())


def _generate_full_cycle_extras(
    night_id: str, data, image_dir: Path, products: Path, force: bool
) -> list[str]:
    """Preserve the existing cycle-wide graph and timelapse products at 20:30."""
    incidents: list[str] = []
    _, graph_notes = generate_graphs(data, products / "graficas", night_id)
    incidents.extend(graph_notes)
    _, timelapse_notes = ensure_timelapses(
        image_dir,
        products,
        night_id,
        force=force,
        night_images=observation_images(data, image_dir, config.MODE_NIGHT),
    )
    incidents.extend(timelapse_notes)
    return incidents


def generate(
    night_id: str,
    scope: str = SCOPE_FULL_CYCLE,
    force: bool = False,
    recovery: bool = False,
) -> int:
    logger = get_logger("productos_informes", "productos_nocturnos.log")
    if not config.ENABLE_LOCAL_PRODUCTS:
        logger.info("Productos locales desactivados por configuración")
        return 0

    paths = paths_for_night(night_id)
    report, summary_csv, summary_txt = _paths_for_scope(night_id, scope)
    if (
        not force
        and report.is_file()
        and summary_csv.is_file()
        and summary_txt.is_file()
    ):
        logger.info(
            "Productos %s existentes; usar --force para regenerar: %s", scope, night_id
        )
        return 0

    with exclusive_lock("local_products.lock", logger) as acquired:
        if not acquired:
            return 0
        if not paths.csv_path.is_file():
            logger.info("Aún no existe CSV para la noche %s", night_id)
            return 0
        data, used_csvs, incidents = read_original_csvs([paths.csv_path], night_id)
        if data.empty:
            logger.error("No hay registros válidos para %s", night_id)
            return 2

        if scope == SCOPE_NIGHT and not _night_mode_finished(data):
            logger.info("El modo NOCHE todavía no ha terminado para %s", night_id)
            return 0
        if scope == SCOPE_NIGHT:
            night_timelapse = paths.products / f"timelapse_{night_id}.mp4"
            # El codificador publica el MP4 definitivo únicamente al terminar.
            # Esperarlo evita competir por CPU durante sus 5--10 minutos.
            if not night_timelapse.is_file() or night_timelapse.stat().st_size == 0:
                if recovery:
                    created, message = ensure_nocturnal_timelapse(
                        paths.images,
                        paths.products,
                        night_id,
                        observation_images(data, paths.images, config.MODE_NIGHT),
                        force=False,
                    )
                    if created is None:
                        logger.error(
                            "No se pudo recuperar el timelapse NOCHE de %s: %s",
                            night_id,
                            message,
                        )
                        return 1
                    logger.info("Timelapse NOCHE recuperado: %s", created)
                else:
                    logger.info(
                        "Esperando a que termine el timelapse NOCHE antes del informe: %s",
                        night_timelapse,
                    )
                    return 0
        if scope == SCOPE_FULL_CYCLE and not mark_closed_if_ready(night_id):
            logger.info("El ciclo completo todavía no ha cerrado para %s", night_id)
            return 0

        scoped_data = _scope_data(data, scope)
        if scoped_data.empty:
            logger.warning(
                "No hay observaciones para el informe %s de %s", scope, night_id
            )
            return 0

        paths.products.mkdir(parents=True, exist_ok=True)
        if scope == SCOPE_FULL_CYCLE:
            incidents.extend(
                _generate_full_cycle_extras(
                    night_id, data, paths.images, paths.products, force
                )
            )

        brightness_summary = None
        brightness_map = None
        brightness_moon_exclusion_affects_night = False
        cloud_frequency_summary = None
        cloud_frequency_map = None
        candidate_summary = None
        if scope == SCOPE_NIGHT and config.BRIGHTNESS_MAP_ENABLED:
            try:
                _monthly_csv, brightness_map = finalize_nightly_brightness(
                    night_id, logger
                )
                brightness_summary = read_nightly_summary(night_id)
                brightness_moon_exclusion_affects_night = moon_exclusion_affects_night(
                    night_id
                )
                if (
                    brightness_summary
                    and brightness_summary.get(
                        "quality_flag_night_global_moon_excluded"
                    ) == "VALID"
                    and brightness_map is None
                ):
                    incidents.append(
                        "Brillo nocturno no presentado: el mapa no pertenece al "
                        "mismo cierre verificable que el resumen horario."
                    )
                    brightness_summary = None
            except FileNotFoundError:
                logger.warning(
                    "No hay mapas horarios de brillo para cerrar %s", night_id
                )
                incidents.append(
                    "Brillo nocturno no disponible: no hay mapas horarios."
                )
            except Exception:
                # Esta rama auxiliar no puede impedir la entrega del informe.
                logger.exception(
                    "No se pudo finalizar el brillo nocturno de %s", night_id
                )
                incidents.append(
                    "Brillo nocturno no disponible por un error al finalizarlo."
                )

        if scope == SCOPE_NIGHT and config.CLOUD_FREQUENCY_ENABLED:
            try:
                _cloud_csv, cloud_frequency_map = finalize_nightly_cloud_frequency(
                    night_id, logger
                )
                cloud_frequency_summary = read_nightly_cloud_frequency_summary(night_id)
                if (
                    cloud_frequency_summary
                    and cloud_frequency_summary.get("quality_flag_night_global") == "VALID"
                    and cloud_frequency_map is None
                ):
                    incidents.append(
                        "Frecuencia espacial de nubosidad no presentada: el mapa no "
                        "pertenece al mismo cierre verificable que el resumen horario."
                    )
                    cloud_frequency_summary = None
            except FileNotFoundError:
                logger.warning(
                    "No hay máscaras finales de nubes para cerrar %s", night_id
                )
                incidents.append(
                    "Mapa nocturno de nubosidad no disponible: no hay máscaras finales."
                )
            except Exception:
                logger.exception(
                    "No se pudo finalizar la nubosidad nocturna de %s", night_id
                )
                incidents.append(
                    "Mapa nocturno de nubosidad no disponible por un error al finalizarlo."
                )

        if scope == SCOPE_NIGHT:
            candidate_summary = read_candidate_summary(paths)

        image = None
        image_info = {}
        if scope == SCOPE_NIGHT:
            image, image_info = select_image_near_mean_cloud_coverage(
                scoped_data, paths.images
            )

        if image is None:
            image, image_info = select_image_near_timestamp(
                data,
                paths.images,
                _fixed_image_target(night_id, scope),
            )
            if image is not None:
                image_info.setdefault(
                    "criterio",
                    "hora fija al no existir nubosidad válida"
                    if scope == SCOPE_NIGHT
                    else "inicio del ciclo",
                )
            else:
                incidents.append("No se encontró una imagen válida para el informe.")

        label = "modo_noche" if scope == SCOPE_NIGHT else SCOPE_FULL_CYCLE
        summary = summarize_group(scoped_data, night_id, label)
        surveillance_metrics = None
        if scope == SCOPE_NIGHT:
            surveillance_metrics = calculate_night_surveillance(data, paths)
            summary.update(surveillance_metrics)
            (paths.products / f"vigilancia_noche_{night_id}.json").write_text(
                json.dumps(surveillance_metrics, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        summary_frame({label: summary}).to_csv(
            summary_csv, index=False, encoding="utf-8"
        )
        summary_txt.write_text(
            _summary_text(scope, summary, used_csvs, incidents), encoding="utf-8"
        )

        ok, error = create_pdf_report(
            report,
            night_id,
            scoped_data,
            scope,
            image,
            image_info,
            used_csvs,
            incidents,
            brightness_summary=brightness_summary,
            brightness_map=brightness_map,
            brightness_moon_exclusion_affects_night=brightness_moon_exclusion_affects_night,
            cloud_frequency_summary=cloud_frequency_summary,
            cloud_frequency_map=cloud_frequency_map,
            surveillance_metrics=surveillance_metrics,
            candidate_summary=candidate_summary,
        )
        if not ok:
            logger.error("Informe %s no generado: %s", scope, error)
            return 1
        marker = (
            "productos_nocturnos_generados.ok"
            if scope == SCOPE_NIGHT
            else "productos_ciclo_completo_generados.ok"
        )
        write_marker(paths.products / marker, "generar_productos_noche.py", "completed")
        logger.info("Productos %s generados: %s", scope, paths.products)
        return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Genera informes locales nocturnos o de ciclo completo."
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--date", help="Noche YYYY-MM-DD")
    target.add_argument(
        "--current-night", action="store_true", help="Noche observacional en curso"
    )
    target.add_argument("--last-closed-night", action="store_true")
    target.add_argument(
        "--recover-pending",
        action="store_true",
        help="Recupera productos pendientes recientes",
    )
    parser.add_argument(
        "--scope", choices=(SCOPE_NIGHT, SCOPE_FULL_CYCLE), default=SCOPE_FULL_CYCLE
    )
    parser.add_argument(
        "--force", action="store_true", help="Regenera productos existentes."
    )
    return parser.parse_args()


def recover_pending_products() -> int:
    """Retry only the latest closed cycles that have source CSV data."""
    logger = get_logger("productos_informes", "productos_nocturnos.log")
    anchor = datetime.strptime(night_id_for_datetime(), "%Y-%m-%d")
    failed = False
    checked = 0
    for days_back in range(1, config.PRODUCTS_RECOVERY_MAX_NIGHTS + 1):
        night_id = (anchor - timedelta(days=days_back)).date().isoformat()
        paths = paths_for_night(night_id)
        if not paths.csv_path.is_file():
            continue
        checked += 1
        logger.info("Recuperación de productos: comprobando %s", night_id)
        for scope in (SCOPE_FULL_CYCLE, SCOPE_NIGHT):
            if generate(night_id, scope=scope, recovery=True) != 0:
                failed = True
    if not checked:
        logger.info("Recuperación de productos: no hay ciclos recientes con CSV")
    return 1 if failed else 0


def main() -> int:
    args = parse_args()
    if args.recover_pending:
        return recover_pending_products()
    if args.date:
        night_id = args.date
    elif args.current_night:
        night_id = night_id_for_datetime()
    else:
        night_id = last_closed_night()
    if not night_id:
        logger = get_logger("productos_informes", "productos_nocturnos.log")
        # El cron de las 20:30 conoce de forma determinista cuál es el último
        # ciclo completo, incluso si una incidencia puntual impide enumerar
        # las carpetas. ``generate`` comprobará igualmente que exista su CSV.
        night_id = (
            (datetime.strptime(night_id_for_datetime(), "%Y-%m-%d") - timedelta(days=1))
            .date()
            .isoformat()
        )
        logger.warning(
            "No se detectó ninguna noche cerrada en %s (detectadas: %s). "
            "Se probará el ciclo cerrado esperado por calendario: %s",
            config.OBSERVATIONS_ROOT,
            ", ".join(list_nights()) or "ninguna",
            night_id,
        )
    return generate(night_id, scope=args.scope, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
