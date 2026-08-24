"""Timelapses locales generados por noche."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app import config


def image_files(image_dir: Path) -> list[Path]:
    if not image_dir.is_dir():
        return []
    return sorted(path for path in image_dir.iterdir() if path.is_file() and path.suffix.lower() in config.TIMELAPSE_IMAGE_EXTENSIONS)


def observation_images(data, image_dir: Path, mode: str | None = None) -> list[Path]:
    """Return existing original images referenced by observations, optionally by mode."""
    if "imagen" not in data.columns:
        return []
    selected = data
    if mode is not None:
        if "mode" not in data.columns:
            return []
        mode_values = data["mode"].astype("string").str.strip().str.upper()
        selected = data.loc[mode_values == mode.upper()]
    names = {Path(str(name)).name for name in selected["imagen"].dropna() if str(name).strip()}
    return sorted(path for path in (image_dir / name for name in names) if path.is_file())


def _concat_file(images: list[Path], fps: int, directory: Path) -> Path:
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", prefix="timelapse_", dir=directory, delete=False)
    with handle:
        duration = 1 / fps
        for image in images:
            escaped = str(image.resolve()).replace("'", "'\\''")
            handle.write(f"file '{escaped}'\n")
            handle.write(f"duration {duration:.8f}\n")
        handle.write(f"file '{str(images[-1].resolve()).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n")
    return Path(handle.name)


def create_timelapse(images: list[Path], output: Path, *, fps: int, crf: int, preset: str, max_width: int | None) -> tuple[bool, str | None]:
    if len(images) < config.TIMELAPSE_MIN_IMAGES:
        return False, "Imágenes insuficientes para timelapse"
    ffmpeg = shutil.which(config.FFMPEG_COMMAND)
    if not ffmpeg:
        return False, "ffmpeg no disponible"
    output.parent.mkdir(parents=True, exist_ok=True)
    concat = _concat_file(images, fps, output.parent)
    temporary = output.with_name(f"{output.stem}.tmp{output.suffix}")
    filters = [f"fps={fps}"]
    if max_width:
        filters.append(f"scale={max_width}:-2")
    command = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-vf", ",".join(filters), "-c:v", config.TIMELAPSE_VIDEO_CODEC, "-crf", str(crf), "-preset", preset, "-pix_fmt", config.TIMELAPSE_PIXEL_FORMAT, "-movflags", "+faststart", str(temporary)]
    try:
        result = subprocess.run(command, text=True, capture_output=True, check=False)
    except OSError as exc:
        return False, str(exc)
    finally:
        concat.unlink(missing_ok=True)
    if result.returncode != 0 or not temporary.is_file() or temporary.stat().st_size == 0:
        temporary.unlink(missing_ok=True)
        return False, result.stderr.strip() or f"ffmpeg terminó con {result.returncode}"
    os.replace(temporary, output)
    return True, None


def ensure_timelapses(
    image_dir: Path,
    products_dir: Path,
    night_id: str,
    force: bool = False,
    night_images: list[Path] | None = None,
) -> tuple[list[Path], list[str]]:
    """Create distinct NOCHE and full-cycle products from original images only."""
    products_dir.mkdir(parents=True, exist_ok=True)
    full_images = image_files(image_dir)
    night_images = night_images if night_images is not None else full_images
    outputs = [
        (products_dir / f"timelapse_{night_id}.mp4", night_images, config.TIMELAPSE_FPS, config.TIMELAPSE_CRF, config.TIMELAPSE_PRESET, config.TIMELAPSE_MAX_WIDTH),
        (products_dir / f"timelapse_fullday_{night_id}.mp4", full_images, config.TIMELAPSE_FULL_DAY_FPS, config.TIMELAPSE_FULL_DAY_CRF, config.TIMELAPSE_FULL_DAY_PRESET, config.TIMELAPSE_FULL_DAY_MAX_WIDTH),
    ]
    created: list[Path] = []
    notes: list[str] = []
    for output, images, fps, crf, preset, width in outputs:
        if output.is_file() and output.stat().st_size > 0 and not force:
            created.append(output)
            continue
        ok, message = create_timelapse(images, output, fps=fps, crf=crf, preset=preset, max_width=width)
        if ok:
            created.append(output)
        else:
            notes.append(f"{output.name}: {message}")
    return created, notes


def ensure_nocturnal_timelapse(
    image_dir: Path,
    products_dir: Path,
    night_id: str,
    night_images: list[Path],
    force: bool = False,
) -> tuple[Path | None, str | None]:
    """Create only the scientific NOCHE timelapse, preserving an existing file."""
    output = products_dir / f"timelapse_{night_id}.mp4"
    if output.is_file() and output.stat().st_size > 0 and not force:
        return output, None
    ok, message = create_timelapse(
        night_images,
        output,
        fps=config.TIMELAPSE_FPS,
        crf=config.TIMELAPSE_CRF,
        preset=config.TIMELAPSE_PRESET,
        max_width=config.TIMELAPSE_MAX_WIDTH,
    )
    return (output if ok else None), message
