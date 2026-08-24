"""Selección de una imagen representativa sin tocar el original."""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
from PIL import Image


def _valid_image(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        with Image.open(path) as image:
            image.verify()
        return True
    except Exception:
        return False


def select_representative_image(
    data: pd.DataFrame,
    image_dir: Path,
    *,
    prefer_night: bool = True,
    position: str = "midpoint",
) -> tuple[Path | None, dict[str, str]]:
    """Select a valid image from the requested observation interval.

    ``prefer_night`` keeps the existing night-report behavior. ``position`` can
    be ``"midpoint"`` or ``"start"``; invalid files are skipped in either case.
    """
    if data.empty or "imagen" not in data.columns:
        return None, {}
    if position not in {"midpoint", "start"}:
        raise ValueError("position must be 'midpoint' or 'start'")
    ordered = data.sort_values("_timestamp")
    if "mode" in ordered.columns:
        mode_mask = ordered["mode"].astype("string").str.strip().str.upper() == "NOCHE"
        night_rows = ordered.loc[mode_mask]
    else:
        night_rows = ordered.iloc[0:0]
    candidates = night_rows if prefer_night and not night_rows.empty else ordered
    if position == "midpoint":
        midpoint = candidates["_timestamp"].min() + (candidates["_timestamp"].max() - candidates["_timestamp"].min()) / 2
        candidates = candidates.assign(_distance=(candidates["_timestamp"] - midpoint).abs()).sort_values("_distance")
    for _, row in candidates.iterrows():
        source = image_dir / Path(str(row["imagen"])).name
        if _valid_image(source):
            return source, {"ruta_original": str(source), "timestamp": row["_timestamp"].isoformat(), "modo": str(row.get("mode", ""))}
    return None, {}


def select_image_near_timestamp(
    data: pd.DataFrame,
    image_dir: Path,
    target: pd.Timestamp,
) -> tuple[Path | None, dict[str, str]]:
    """Return the valid observation image closest to a fixed report time.

    The report targets are deliberately fixed (01:00 for NOCHE and 18:00 for
    the full cycle). If the exact capture is corrupt or absent, the first valid
    neighbouring capture is used instead.
    """
    if data.empty or "imagen" not in data.columns:
        return None, {}
    target_timestamp = pd.Timestamp(target)
    if target_timestamp.tzinfo is not None:
        target_timestamp = target_timestamp.tz_localize(None)
    candidates = data.sort_values("_timestamp").assign(
        _distance=(data["_timestamp"] - target_timestamp).abs()
    ).sort_values("_distance")
    for _, row in candidates.iterrows():
        source = image_dir / Path(str(row["imagen"])).name
        if _valid_image(source):
            return source, {
                "ruta_original": str(source),
                "timestamp": row["_timestamp"].isoformat(),
                "modo": str(row.get("mode", "")),
                "objetivo": target_timestamp.isoformat(),
            }
    return None, {}


def select_image_near_mean_cloud_coverage(
    data: pd.DataFrame,
    image_dir: Path,
) -> tuple[Path | None, dict[str, str]]:
    """Elegir una imagen NOCHE válida cuya nubosidad sea próxima a la media."""
    cloud_column = "cobertura_nubes_area_cielo_pct"
    if data.empty or "imagen" not in data.columns or cloud_column not in data.columns:
        return None, {}

    candidates = data.copy()
    if "mode" in candidates.columns:
        night_rows = candidates.loc[candidates["mode"].astype("string").str.strip().str.upper() == "NOCHE"]
        if not night_rows.empty:
            candidates = night_rows.copy()
    candidates["_cloud_coverage"] = pd.to_numeric(candidates[cloud_column], errors="coerce")
    candidates = candidates.dropna(subset=["_cloud_coverage"])
    if candidates.empty:
        return None, {}

    mean_coverage = float(candidates["_cloud_coverage"].mean())
    candidates["_distance_to_mean"] = (candidates["_cloud_coverage"] - mean_coverage).abs()
    candidates = candidates.sort_values(["_distance_to_mean", "_timestamp"])
    for _, row in candidates.iterrows():
        source = image_dir / Path(str(row["imagen"])).name
        if _valid_image(source):
            return source, {
                "ruta_original": str(source),
                "timestamp": row["_timestamp"].isoformat(),
                "modo": str(row.get("mode", "")),
                "criterio": "cobertura nubosa próxima a la media nocturna",
                "cobertura_media_area_cielo_pct": f"{mean_coverage:.3f}",
                "cobertura_imagen_area_cielo_pct": f"{float(row['_cloud_coverage']):.3f}",
            }
    return None, {}


def copy_representative_image(source: Path | None, destination: Path) -> bool:
    if source is None:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return True
