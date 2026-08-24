"""Informe automático con la maqueta validada para el observatorio."""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from app.modules.informe_pdf_design import create_report


def create_pdf_report(
    destination: Path,
    night_id: str,
    data: pd.DataFrame,
    scope: str,
    representative_image: Path | None,
    representative_image_info: dict[str, str] | None,
    used_csvs: list[str],
    incidents: list[str],
    brightness_summary: dict[str, str] | None = None,
    brightness_map: Path | None = None,
    brightness_moon_exclusion_affects_night: bool = False,
    cloud_frequency_summary: dict[str, str] | None = None,
    cloud_frequency_map: Path | None = None,
    surveillance_metrics: dict[str, object] | None = None,
    candidate_summary: dict[str, object] | None = None,
) -> tuple[bool, str | None]:
    """Create a nocturnal or full-cycle report with the approved layout."""
    temporary = destination.with_name(f".{destination.stem}.tmp.pdf")
    try:
        create_report(
            temporary,
            night_id,
            data,
            scope,
            representative_image,
            representative_image_info,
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
        os.replace(temporary, destination)
        return True, None
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        return False, str(exc)
