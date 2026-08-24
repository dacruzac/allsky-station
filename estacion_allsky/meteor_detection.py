"""Detector nocturno diferido de trazas finas compatibles con meteoros.

No controla la cámara ni modifica el CSV científico. Procesa una noche ya
cerrada y conserva las fotografías candidatas para revisión humana.
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from app import config
from app.modules.noches import NightPaths


@dataclass
class Candidate:
    timestamp: str
    mode: str
    image: str
    score: float
    raw_line_score: float
    line_length_px: float
    line_width_px: float
    mean_detail: float
    peak_detail: int
    threshold: int
    ridge_support: float
    ridge_two_sided_contrast: float
    ridge_side_asymmetry: float
    ridge_inner_contrast: float
    temporal_ridge_support: float
    temporal_two_sided_excess: float
    temporal_neighbor_change: float
    candidate_image: str


@dataclass
class PotentialCandidate:
    row_index: int
    score: float
    raw_line_score: float
    line: tuple[int, int, int, int]
    line_length_px: float
    line_width_px: float
    mean_detail: float
    peak_detail: int
    threshold: int
    ridge_support: float
    ridge_two_sided_contrast: float
    ridge_side_asymmetry: float
    ridge_inner_contrast: float
    temporal_ridge_support: float
    temporal_two_sided_excess: float
    temporal_neighbor_change: float


def _parse_timestamp(row: dict[str, str]) -> datetime:
    value = row.get("timestamp", "")
    if value:
        return datetime.fromisoformat(value)
    return datetime.strptime(Path(row["imagen"]).stem, "%Y%m%d_%H%M%S")


def _legacy_observing_period(image_name: str) -> bool:
    """Conservative fallback for exports that do not contain a mode column."""
    try:
        hour = datetime.strptime(Path(image_name).stem, "%Y%m%d_%H%M%S").hour
    except ValueError:
        return False
    return (
        hour >= config.METEOR_DETECTION_LEGACY_EVENING_HOUR
        or hour < config.METEOR_DETECTION_LEGACY_MORNING_HOUR
    )


def load_observation_rows(paths: NightPaths) -> list[dict[str, str]]:
    """Load NOCHE/CREPUSCULO rows, with a safe legacy time fallback."""
    csv_rows: list[dict[str, str]] = []
    with paths.csv_path.open(newline="", encoding="utf-8") as handle:
        for source in csv.DictReader(handle):
            row = dict(source)
            if row.get("imagen"):
                row["imagen"] = Path(row["imagen"]).name
            csv_rows.append(row)

    allowed = {config.MODE_NIGHT, config.MODE_TWILIGHT}
    rows = [
        row for row in csv_rows
        if row.get("mode", "").strip().upper() in allowed
        and (paths.images / row.get("imagen", "")).is_file()
    ]
    if not rows:
        by_image = {row.get("imagen", ""): row for row in csv_rows}
        for image_path in sorted(paths.images.glob("*.jpg")):
            if not _legacy_observing_period(image_path.name):
                continue
            row = dict(by_image.get(image_path.name, {}))
            row["imagen"] = image_path.name
            row["timestamp"] = row.get("timestamp") or datetime.strptime(
                image_path.stem, "%Y%m%d_%H%M%S"
            ).isoformat()
            row["mode"] = "HORARIO_FALLBACK"
            rows.append(row)

    rows.sort(key=_parse_timestamp)
    if len(rows) < 3:
        raise RuntimeError("No hay suficientes imágenes consecutivas de noche o crepúsculo")
    return rows


def _cloud_cover_percent(row: dict[str, str]) -> float | None:
    try:
        value = row.get("cobertura_nubes_area_cielo_pct", "").strip()
        return float(value) if value else None
    except ValueError:
        return None


def _usable_triplet(rows: list[dict[str, str]]) -> bool:
    return not any(
        value is not None and value > config.METEOR_DETECTION_MAX_CLOUD_COVER_PERCENT
        for value in (_cloud_cover_percent(row) for row in rows)
    )


def _visibility_weight(row: dict[str, str]) -> float:
    cloud_cover = _cloud_cover_percent(row)
    if cloud_cover is not None:
        return max(0.05, (1.0 - cloud_cover / 100.0) ** 3)
    if row.get("mode", "").strip().upper() == config.MODE_TWILIGHT:
        return 0.12
    return 1.0


def _read_gray(path: Path) -> np.ndarray | None:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    size = config.METEOR_DETECTION_WORK_SIZE
    return cv2.resize(image, (size, size), interpolation=cv2.INTER_AREA)


def _sky_mask(radius_fraction: float) -> np.ndarray:
    size = config.METEOR_DETECTION_WORK_SIZE
    mask = np.zeros((size, size), dtype=np.uint8)
    cv2.circle(mask, (size // 2, size // 2), int(size * radius_fraction), 255, -1)
    return mask.astype(bool)


def _lunar_glare_center(current: np.ndarray, mask: np.ndarray) -> tuple[int, int] | None:
    if not config.METEOR_DETECTION_LUNAR_EXCLUSION_ENABLED:
        return None
    blurred = cv2.GaussianBlur(
        current, (0, 0), sigmaX=config.METEOR_DETECTION_LUNAR_BLUR_SIGMA
    )
    _minimum, peak, _minimum_location, peak_location = cv2.minMaxLoc(
        blurred, mask=mask.astype(np.uint8)
    )
    if peak < config.METEOR_DETECTION_LUNAR_MIN_PEAK:
        return None
    return int(peak_location[0]), int(peak_location[1])


def _line_within_radius(
    line: tuple[int, int, int, int], center: tuple[int, int], radius: float
) -> bool:
    x1, y1, x2, y2 = (float(value) for value in line)
    cx, cy = center
    dx, dy = x2 - x1, y2 - y1
    length_squared = dx * dx + dy * dy
    if length_squared == 0:
        return float(np.hypot(x1 - cx, y1 - cy)) <= radius
    fraction = np.clip(((cx - x1) * dx + (cy - y1) * dy) / length_squared, 0.0, 1.0)
    return float(np.hypot(x1 + fraction * dx - cx, y1 + fraction * dy - cy)) <= radius


def _without_lunar_glare(mask: np.ndarray, center: tuple[int, int] | None) -> np.ndarray:
    if center is None:
        return mask
    filtered = mask.astype(np.uint8).copy()
    cv2.circle(filtered, center, config.METEOR_DETECTION_LUNAR_RADIUS_PX, 0, -1)
    return filtered.astype(bool)


def _temporal_detail(previous: np.ndarray, current: np.ndarray, following: np.ndarray) -> np.ndarray:
    reference = np.median(np.stack((previous, following)), axis=0).astype(np.uint8)
    residual = cv2.subtract(current, reference)
    broad = cv2.GaussianBlur(
        residual, (0, 0), sigmaX=config.METEOR_DETECTION_DETAIL_BLUR_SIGMA
    )
    return cv2.subtract(residual, broad)


def _threshold(detail: np.ndarray, mask: np.ndarray) -> int:
    values = detail[mask]
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    return max(
        config.METEOR_DETECTION_MIN_DETAIL_THRESHOLD,
        int(round(median + 8.0 * 1.4826 * mad)),
    )


def _line_samples(line: tuple[int, int, int, int]) -> tuple[np.ndarray, np.ndarray]:
    x1, y1, x2, y2 = line
    count = max(7, int(np.hypot(x2 - x1, y2 - y1) * 1.5))
    size = config.METEOR_DETECTION_WORK_SIZE - 1
    return (
        np.clip(np.rint(np.linspace(x1, x2, count)).astype(int), 0, size),
        np.clip(np.rint(np.linspace(y1, y2, count)).astype(int), 0, size),
    )


def _ridge_profile(current: np.ndarray, line: tuple[int, int, int, int]) -> tuple[float, float, float]:
    x1, y1, x2, y2 = line
    length = float(np.hypot(x2 - x1, y2 - y1))
    if length <= 0:
        return 0.0, 0.0, float("inf")
    xs, ys = _line_samples(line)
    normal_x, normal_y = -(y2 - y1) / length, (x2 - x1) / length
    size = config.METEOR_DETECTION_WORK_SIZE - 1
    offset = config.METEOR_DETECTION_RIDGE_SIDE_OFFSET_PX
    plus_x = np.clip(np.rint(xs + normal_x * offset).astype(int), 0, size)
    plus_y = np.clip(np.rint(ys + normal_y * offset).astype(int), 0, size)
    minus_x = np.clip(np.rint(xs - normal_x * offset).astype(int), 0, size)
    minus_y = np.clip(np.rint(ys - normal_y * offset).astype(int), 0, size)
    center = current[ys, xs].astype(np.float32)
    plus, minus = current[plus_y, plus_x].astype(np.float32), current[minus_y, minus_x].astype(np.float32)
    contrast = center - np.maximum(plus, minus)
    return float(np.mean(contrast > 0.0)), float(np.median(contrast)), float(np.median(np.abs(plus - minus)))


def _inner_ridge_contrast(current: np.ndarray, line: tuple[int, int, int, int]) -> float:
    x1, y1, x2, y2 = line
    length = float(np.hypot(x2 - x1, y2 - y1))
    if length <= 0:
        return float("-inf")
    xs, ys = _line_samples(line)
    normal_x, normal_y = -(y2 - y1) / length, (x2 - x1) / length
    size = config.METEOR_DETECTION_WORK_SIZE - 1
    plus_x = np.clip(np.rint(xs + normal_x).astype(int), 0, size)
    plus_y = np.clip(np.rint(ys + normal_y).astype(int), 0, size)
    minus_x = np.clip(np.rint(xs - normal_x).astype(int), 0, size)
    minus_y = np.clip(np.rint(ys - normal_y).astype(int), 0, size)
    wings = np.maximum(current[plus_y, plus_x], current[minus_y, minus_x]).astype(np.float32)
    return float(np.median(current[ys, xs].astype(np.float32) - wings))


def _temporal_ridge_profile(
    previous: np.ndarray, current: np.ndarray, following: np.ndarray, line: tuple[int, int, int, int]
) -> tuple[float, float, float]:
    xs, ys = _line_samples(line)
    values = current[ys, xs].astype(np.float32)
    neighbour_maximum = np.maximum(previous[ys, xs], following[ys, xs]).astype(np.float32)
    excess = values - neighbour_maximum
    neighbour_change = np.abs(previous[ys, xs].astype(np.float32) - following[ys, xs].astype(np.float32))
    return float(np.mean(excess > 0.0)), float(np.median(excess)), float(np.median(neighbour_change))


def _line_candidates(
    detail: np.ndarray, binary: np.ndarray, labels: np.ndarray, stats: np.ndarray,
    mask: np.ndarray, threshold: int, current: np.ndarray,
) -> list[tuple[float, tuple[int, int, int, int], float, float, float, int, float, float, float, float]]:
    cv2.setRNGSeed(1)
    lines = cv2.HoughLinesP(
        binary, 1, np.pi / 180, threshold=4,
        minLineLength=int(config.METEOR_DETECTION_MIN_LINE_LENGTH), maxLineGap=5,
    )
    if lines is None or len(lines) > config.METEOR_DETECTION_MAX_HOUGH_SEGMENTS:
        return []
    found = []
    # OpenCV can return either (N, 1, 4) or (N, 4), depending on its build.
    # Normalising the result prevents a scalar numpy.int32 from aborting the
    # complete nightly photographic meteor analysis.
    for raw in np.asarray(lines).reshape(-1, 4):
        line = tuple(int(value) for value in raw)
        x1, y1, x2, y2 = line
        if not (mask[y1, x1] and mask[y2, x2]):
            continue
        length = float(np.hypot(x2 - x1, y2 - y1))
        if length < config.METEOR_DETECTION_MIN_LINE_LENGTH:
            continue
        xs, ys = _line_samples(line)
        values = detail[ys, xs]
        support, mean_detail, peak_detail = float(np.mean(values >= threshold)), float(np.mean(values)), int(np.max(values))
        if support < 0.45 or mean_detail < threshold * 1.15:
            continue
        labels_for_line = labels[ys, xs]
        labels_for_line = labels_for_line[labels_for_line > 0]
        if labels_for_line.size == 0:
            continue
        component_area = max(int(stats[label, cv2.CC_STAT_AREA]) for label in np.unique(labels_for_line))
        width = component_area / length
        if component_area > max(90, int(length * 5.0 + 35)) or width > 5.5:
            continue
        ridge_support, ridge_contrast, ridge_asymmetry = _ridge_profile(current, line)
        ridge_inner = _inner_ridge_contrast(current, line)
        if (
            ridge_support < config.METEOR_DETECTION_RIDGE_MIN_SUPPORT
            or ridge_contrast < config.METEOR_DETECTION_RIDGE_MIN_TWO_SIDED_CONTRAST
            or ridge_asymmetry > config.METEOR_DETECTION_RIDGE_MAX_SIDE_ASYMMETRY
            or ridge_inner < config.METEOR_DETECTION_RIDGE_MIN_INNER_CONTRAST
        ):
            continue
        score = length * (mean_detail / threshold) * support / (1.0 + width / 4.0)
        found.append((score, line, length, width, mean_detail, peak_detail, ridge_support, ridge_contrast, ridge_asymmetry, ridge_inner))
    return found


def _distinct_traces(
    detail: np.ndarray, mask: np.ndarray, lunar_center: tuple[int, int] | None, current: np.ndarray,
) -> list[tuple[float, tuple[int, int, int, int], float, float, float, int, int, float, float, float, float]]:
    threshold = _threshold(detail, mask)
    binary = np.where((detail >= threshold) & mask, 255, 0).astype(np.uint8)
    _count, labels, stats, _centroids = cv2.connectedComponentsWithStats(binary)
    allowed = np.zeros(len(stats), dtype=bool)
    allowed[1:] = stats[1:, cv2.CC_STAT_AREA] <= 350
    filtered = np.where(allowed[labels], 255, 0).astype(np.uint8)
    if int(np.count_nonzero(filtered)) > config.METEOR_DETECTION_MAX_DETAIL_PIXELS:
        return []
    selected = []
    for trace in sorted(_line_candidates(detail, filtered, labels, stats, mask, threshold, current), key=lambda item: item[0], reverse=True):
        score, line, length, *_rest = trace
        if lunar_center is not None and _line_within_radius(line, lunar_center, config.METEOR_DETECTION_LUNAR_RADIUS_PX):
            continue
        x1, y1, x2, y2 = line
        midpoint = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
        direction = np.array((x2 - x1, y2 - y1), dtype=float) / length
        duplicate = False
        for _old_score, old_line, old_length, *_old_rest in selected:
            ox1, oy1, ox2, oy2 = old_line
            old_midpoint = ((ox1 + ox2) / 2.0, (oy1 + oy2) / 2.0)
            old_direction = np.array((ox2 - ox1, oy2 - oy1), dtype=float) / old_length
            if float(np.hypot(midpoint[0] - old_midpoint[0], midpoint[1] - old_midpoint[1])) < 14.0 and abs(float(np.dot(direction, old_direction))) > 0.82:
                duplicate = True
                break
        if not duplicate:
            selected.append((*trace[:6], threshold, *trace[6:]))
        if len(selected) >= config.METEOR_DETECTION_MAX_DISTINCT_TRACES_PER_IMAGE:
            break
    return selected


def _write_candidate(image_path: Path, output_dir: Path, candidate: PotentialCandidate) -> str:
    original = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if original is None:
        raise ValueError(f"No se pudo leer la imagen candidata: {image_path}")
    height, width = original.shape[:2]
    scale_x, scale_y = width / config.METEOR_DETECTION_WORK_SIZE, height / config.METEOR_DETECTION_WORK_SIZE
    x1, y1, x2, y2 = candidate.line
    padding = max(18, int(round(candidate.line_length_px * 0.35)))
    left, top = max(0, int(round((min(x1, x2) - padding) * scale_x))), max(0, int(round((min(y1, y2) - padding) * scale_y)))
    right, bottom = min(width - 1, int(round((max(x1, x2) + padding) * scale_x))), min(height - 1, int(round((max(y1, y2) + padding) * scale_y)))
    cv2.rectangle(original, (left, top), (right, bottom), (0, 0, 0), 3, cv2.LINE_AA)
    cv2.rectangle(original, (left, top), (right, bottom), (0, 255, 255), 1, cv2.LINE_AA)
    name = f"{image_path.stem}_{x1:04d}_{y1:04d}_{x2:04d}_{y2:04d}_candidato.jpg"
    destination = output_dir / name
    if not cv2.imwrite(str(destination), original, [cv2.IMWRITE_JPEG_QUALITY, 97]):
        raise OSError(f"No se pudo escribir {destination}")
    return name


def detect_night(paths: NightPaths, force: bool = False) -> tuple[list[Candidate], Path]:
    """Run the validated detector and write candidates at the night root."""
    output_dir = paths.meteor_candidates
    marker = output_dir / "deteccion_meteoros.ok"
    if marker.exists() and not force:
        return [], output_dir
    rows = load_observation_rows(paths)
    output_dir.mkdir(parents=True, exist_ok=True)
    mask = _sky_mask(config.METEOR_DETECTION_SKY_RADIUS_FRACTION)
    twilight_mask = _sky_mask(config.METEOR_DETECTION_TWILIGHT_SKY_RADIUS_FRACTION)
    potentials: list[PotentialCandidate] = []
    cache: dict[int, np.ndarray | None] = {}

    def frame(index: int) -> np.ndarray | None:
        if index not in cache:
            cache[index] = _read_gray(paths.images / rows[index]["imagen"])
        return cache[index]

    for index in range(1, len(rows) - 1):
        previous, current, following = rows[index - 1:index + 2]
        if (_parse_timestamp(current) - _parse_timestamp(previous)).total_seconds() > config.METEOR_DETECTION_MAX_NEIGHBOR_GAP_SECONDS:
            continue
        if (_parse_timestamp(following) - _parse_timestamp(current)).total_seconds() > config.METEOR_DETECTION_MAX_NEIGHBOR_GAP_SECONDS:
            continue
        if not _usable_triplet([previous, current, following]):
            continue
        frames = [frame(index - 1), frame(index), frame(index + 1)]
        for stale_index in list(cache):
            if stale_index < index - 1:
                del cache[stale_index]
        if any(item is None for item in frames):
            continue
        detection_mask = twilight_mask if current.get("mode", "").strip().upper() == config.MODE_TWILIGHT else mask
        moon_center = _lunar_glare_center(frames[1], mask)
        detection_mask = _without_lunar_glare(detection_mask, moon_center)
        detail = _temporal_detail(frames[0], frames[1], frames[2])
        for score, line, length, width, mean_detail, peak_detail, threshold, ridge_support, ridge_contrast, ridge_asymmetry, ridge_inner in _distinct_traces(detail, detection_mask, moon_center, frames[1]):
            temporal_support, temporal_excess, temporal_change = _temporal_ridge_profile(frames[0], frames[1], frames[2], line)
            if temporal_support < config.METEOR_DETECTION_TEMPORAL_RIDGE_MIN_SUPPORT:
                continue
            potentials.append(PotentialCandidate(
                index, score * _visibility_weight(current), score, line, length, width, mean_detail,
                peak_detail, threshold, ridge_support, ridge_contrast, ridge_asymmetry, ridge_inner,
                temporal_support, temporal_excess, temporal_change,
            ))

    ordered_potentials = sorted(potentials, key=lambda item: item.score, reverse=True)
    if config.METEOR_DETECTION_MAX_CANDIDATES_PER_NIGHT > 0:
        ordered_potentials = ordered_potentials[:config.METEOR_DETECTION_MAX_CANDIDATES_PER_NIGHT]
    candidates: list[Candidate] = []
    for potential in ordered_potentials:
        current = rows[potential.row_index]
        filename = _write_candidate(paths.images / current["imagen"], output_dir, potential)
        candidates.append(Candidate(
            timestamp=current["timestamp"], mode=current.get("mode", ""), image=current["imagen"],
            score=round(potential.score, 3), raw_line_score=round(potential.raw_line_score, 3),
            line_length_px=round(potential.line_length_px, 3), line_width_px=round(potential.line_width_px, 3),
            mean_detail=round(potential.mean_detail, 3), peak_detail=potential.peak_detail, threshold=potential.threshold,
            ridge_support=round(potential.ridge_support, 3), ridge_two_sided_contrast=round(potential.ridge_two_sided_contrast, 3),
            ridge_side_asymmetry=round(potential.ridge_side_asymmetry, 3), ridge_inner_contrast=round(potential.ridge_inner_contrast, 3),
            temporal_ridge_support=round(potential.temporal_ridge_support, 3), temporal_two_sided_excess=round(potential.temporal_two_sided_excess, 3),
            temporal_neighbor_change=round(potential.temporal_neighbor_change, 3), candidate_image=filename,
        ))

    with (output_dir / "candidatos_meteoros.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=Candidate.__annotations__.keys())
        writer.writeheader()
        writer.writerows(asdict(candidate) for candidate in candidates)
    summary = {"night_id": paths.night_id, "candidate_count": len(candidates), "included_modes": [config.MODE_NIGHT, config.MODE_TWILIGHT], "algorithm": "trazas_temporales_simetria_multiescala_v1"}
    (output_dir / "resumen_meteoros.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    marker.write_text(f"night_id={paths.night_id}\ncandidate_count={len(candidates)}\nstatus=completed\n", encoding="utf-8")
    return candidates, output_dir
