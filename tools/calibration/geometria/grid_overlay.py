"""UTF-8, model-faithful exports for the all-sky angular grid.

The JSON is the canonical representation: every image and SVG is rendered from
the same point lists and label positions stored there.
"""
from __future__ import annotations

import html
import importlib.util
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


DEGREE_SYMBOL = "\N{DEGREE SIGN}"
ALTITUDES = tuple(range(10, 90, 10))
AZIMUTHS = tuple(range(0, 360, 30))
# Las etiquetas de azimut se sitúan todas a esta misma altura aparente. Así
# quedan a una distancia angular homogénea del borde, sin aproximar la
# geometría como una circunferencia centrada en el centro óptico.
AZIMUTH_LABEL_ALTITUDE_DEG = 8.0
ALTITUDE_LABEL_AXIS_AZIMUTH_DEG = 180.0


def _font_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    configured = os.environ.get("ALLSKY_GRID_FONT", "").strip()
    candidates = [
        Path(configured).expanduser() if configured else None,
        base / "assets" / "DejaVuSans.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "No se encontró una fuente Unicode. Instale fonts-dejavu-core o defina "
        "ALLSKY_GRID_FONT con la ruta de una fuente TrueType disponible."
    )


def _load_pixel_geometry(output_dir: Path):
    path = output_dir / "pixel_geometry.py"
    spec = importlib.util.spec_from_file_location("grid_pixel_geometry", path)
    if not spec or not spec.loader:
        raise ValueError("No se pudo cargar pixel_geometry.py para la rejilla.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _line_points(module, samples, width, height):
    points, kept = [], []
    for azimuth, altitude in samples:
        try:
            x, y = module.horizontal_to_pixel(float(azimuth), float(altitude))
        except ValueError:
            continue
        if 0 <= x < width and 0 <= y < height:
            points.append([round(x, 3), round(y, 3)])
            kept.append({"azimuth_deg": round(float(azimuth), 6), "altitude_deg": round(float(altitude), 6)})
    return points, kept


def _svg_document(data):
    width, height = data["image_width"], data["image_height"]
    style = data["label_style"]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
    ]
    for line in data["altitude_lines"]:
        points = " ".join(f"{x},{y}" for x, y in line["points"])
        parts.append(
            f'<polyline points="{points}" fill="none" '
            f'stroke="{style["altitude_line_color"]}" '
            f'stroke-opacity="{style["altitude_line_alpha"] / 255:.3f}" '
            f'stroke-width="{style["line_width_px"]}"/>'
        )
    for line in data["azimuth_lines"]:
        points = " ".join(f"{x},{y}" for x, y in line["points"])
        parts.append(
            f'<polyline points="{points}" fill="none" '
            f'stroke="{style["azimuth_line_color"]}" '
            f'stroke-opacity="{style["azimuth_line_alpha"] / 255:.3f}" '
            f'stroke-width="{style["line_width_px"]}"/>'
        )
    for label in data["labels"]:
        text = html.escape(label["text"])
        y = label["y"] + label["font_size_px"]
        parts.append(
            f'<text x="{label["x"]}" y="{y}" font-family="DejaVu Sans, sans-serif" '
            f'font-size="{label["font_size_px"]}" fill="#ffffff" fill-opacity="0.88" '
            f'stroke="#000000" stroke-opacity="0.72" stroke-width="{style["outline_width_px"]}" '
            f'paint-order="stroke">{text}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def generate_grid_overlay_exports(output_dir, image_path, solution, geometry, diagnostic):
    """Generate all grid products from the saved winning calibration.

    ``solution`` is checked against ``calibration.json`` but is not a source of
    replacement parameters. The point mapping always calls the generated
    ``horizontal_to_pixel`` belonging to that saved calibration.
    """
    out = Path(output_dir)
    calibration_path = out / "calibration.json"
    if not calibration_path.exists():
        raise FileNotFoundError("Falta calibration.json antes de generar la rejilla.")
    calibration = json.loads(calibration_path.read_text(encoding="utf-8"))
    if calibration.get("projection_model") != solution["model"]:
        raise ValueError("calibration.json no coincide con el modelo ganador.")
    if bool(calibration.get("mirrored")) != bool(solution["mirrored"]):
        raise ValueError("calibration.json no coincide con la paridad ganadora.")

    image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"No se pudo leer imagen para rejilla: {image_path}")
    height, width = image.shape[:2]
    module = _load_pixel_geometry(out)

    resolution_scale = min(width, height) / 3000.0
    style = {
        # Estilo deliberadamente ligero para que una estrella no quede oculta
        # por la rejilla al superponerla sobre la imagen all-sky.
        "font_size_angle_px": max(16, int(round(28 * resolution_scale))),
        "font_size_azimuth_px": max(14, int(round(24 * resolution_scale))),
        "font_size_cardinal_px": max(24, int(round(42 * resolution_scale))),
        "font_size_zenith_px": max(20, int(round(32 * resolution_scale))),
        "outline_width_px": max(1, int(round(1 * resolution_scale))),
        "line_width_px": max(1, int(round(1 * resolution_scale))),
        "altitude_line_alpha": 135,
        "azimuth_line_alpha": 120,
        "altitude_line_color": "#e6a573",
        "azimuth_line_color": "#b9b9b9",
        "text_fill_rgba": [255, 255, 255, 205],
        "outline_fill_rgba": [0, 0, 0, 150],
    }
    font_path = _font_path()
    fonts = {
        "angle": ImageFont.truetype(str(font_path), style["font_size_angle_px"]),
        "azimuth": ImageFont.truetype(str(font_path), style["font_size_azimuth_px"]),
        "cardinal": ImageFont.truetype(str(font_path), style["font_size_cardinal_px"]),
        "zenith": ImageFont.truetype(str(font_path), style["font_size_zenith_px"]),
    }
    font_sizes = {kind: style[f"font_size_{kind}_px"] for kind in fonts}
    parameters = calibration.get("parameters", {})
    center_x, center_y, radius = float(geometry["center_x"]), float(geometry["center_y"]), float(geometry["radius_px"])
    try:
        zenith_x, zenith_y = module.horizontal_to_pixel(0.0, 90.0)
    except ValueError:
        zenith_x, zenith_y = center_x, center_y

    data = {
        "calibration_source": "calibration.json",
        "image_width": width,
        "image_height": height,
        "center_x": center_x,
        "center_y": center_y,
        "fisheye_radius_px": radius,
        "zenith_x": round(zenith_x, 3),
        "zenith_y": round(zenith_y, 3),
        "north_angle_deg": calibration["north_angle_in_image_deg"],
        "north_angle_in_image_deg": calibration["north_angle_in_image_deg"],
        "tilt_magnitude_deg": calibration["tilt_magnitude_deg"],
        "tilt_direction_azimuth_deg": calibration["tilt_direction_azimuth_deg"],
        "mirrored": bool(calibration["mirrored"]),
        "projection_model": calibration["projection_model"],
        "model_parameters": {
            "a1_px_per_rad": parameters.get("a1_px_per_rad"),
            "a3_px_per_rad3": parameters.get("a3_px_per_rad3"),
        },
        "label_encoding": "UTF-8",
        "degree_symbol": "U+00B0",
        "label_style": style,
        "altitude_label_axis_azimuth_deg": ALTITUDE_LABEL_AXIS_AZIMUTH_DEG,
        "azimuth_label_altitude_deg": AZIMUTH_LABEL_ALTITUDE_DEG,
        "altitude_lines": [],
        "azimuth_lines": [],
        "labels": [],
    }
    for altitude in ALTITUDES:
        points, samples = _line_points(module, ((azimuth, altitude) for azimuth in range(361)), width, height)
        data["altitude_lines"].append({"altitude_deg": altitude, "points": points, "samples": samples})
    for azimuth in AZIMUTHS:
        points, samples = _line_points(module, ((azimuth, altitude) for altitude in range(91)), width, height)
        data["azimuth_lines"].append({"azimuth_deg": azimuth, "points": points, "samples": samples})

    debug = image.copy()
    transparent = np.zeros((height, width, 4), dtype=np.uint8)

    def draw_line(points, bgr, alpha):
        if len(points) < 2:
            return
        polyline = np.asarray(np.rint(points), dtype=np.int32)
        cv2.polylines(debug, [polyline], False, bgr, style["line_width_px"], cv2.LINE_AA)
        cv2.polylines(transparent, [polyline], False, (*bgr, alpha), style["line_width_px"], cv2.LINE_AA)

    for line in data["altitude_lines"]:
        draw_line(line["points"], (115, 165, 230), style["altitude_line_alpha"])
    for line in data["azimuth_lines"]:
        draw_line(line["points"], (185, 185, 185), style["azimuth_line_alpha"])

    scratch = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    scratch_draw = ImageDraw.Draw(scratch)
    reserved = []

    def candidates(azimuths, altitudes):
        answer = []
        for azimuth in azimuths:
            for altitude in altitudes:
                try:
                    answer.append(module.horizontal_to_pixel(float(azimuth % 360), float(altitude)))
                except ValueError:
                    continue
        return answer

    def box_is_valid(box):
        left, top, right, bottom = box
        if left < 4 or top < 4 or right >= width - 4 or bottom >= height - 4:
            return False
        safe_radius = radius - style["outline_width_px"] - 3
        corners = ((left, top), (right, top), (left, bottom), (right, bottom))
        if not all((x-center_x)**2 + (y-center_y)**2 <= safe_radius**2 for x, y in corners):
            return False
        return not any(not (right < old[0] or left > old[2] or bottom < old[1] or top > old[3]) for old in reserved)

    def place_label(text, kind, value_deg, anchors, offsets=None, anchor_altitude_deg=None):
        font = fonts[kind]
        outline = style["outline_width_px"]
        text_box = scratch_draw.textbbox((0, 0), text, font=font, stroke_width=outline)
        text_width, text_height = text_box[2] - text_box[0], text_box[3] - text_box[1]
        offsets = offsets or ((0, 0), (12, -12), (-12, -12), (12, 12), (-12, 12), (24, 0), (-24, 0))
        for anchor_x, anchor_y in anchors:
            for dx, dy in offsets:
                x = int(round(anchor_x - text_width / 2 + dx))
                y = int(round(anchor_y - text_height / 2 + dy))
                box = (x-outline, y-outline, x+text_width+outline, y+text_height+outline)
                if box_is_valid(box):
                    reserved.append(box)
                    entry = {"text": text, "type": kind, "x": x, "y": y, "anchor_x": round(anchor_x, 3), "anchor_y": round(anchor_y, 3), "font_size_px": font_sizes[kind]}
                    if value_deg is not None:
                        entry["value_deg"] = value_deg
                    if anchor_altitude_deg is not None:
                        entry["anchor_altitude_deg"] = anchor_altitude_deg
                    data["labels"].append(entry)
                    return

    # Las alturas se leen como una escala ordenada junto al eje Sur: 10 grados
    # queda cerca del borde y 80 grados, cerca del cenit. El desfase lateral
    # uniforme deja libre la línea radial Sur para su etiqueta de azimut.
    for altitude in ALTITUDES:
        place_label(
            f"{altitude}{DEGREE_SYMBOL}",
            "angle",
            altitude,
            candidates((ALTITUDE_LABEL_AXIS_AZIMUTH_DEG,), (altitude,)),
            offsets=((-76, 0), (-88, -10), (-88, 10), (-100, 0)),
            anchor_altitude_deg=altitude,
        )

    # Cada radio lleva su azimut numérico a la misma altura (8°): se calcula
    # con horizontal_to_pixel(), por lo que respeta inclinación, paridad y
    # proyección incluso si el borde no es una circunferencia ideal.
    def inward_offsets(anchor_x, anchor_y):
        dx, dy = zenith_x - anchor_x, zenith_y - anchor_y
        norm = max(float(np.hypot(dx, dy)), 1.0)
        ux, uy = dx / norm, dy / norm
        return tuple((int(round(distance * ux)), int(round(distance * uy))) for distance in (18, 32, 46, 60))

    for azimuth in AZIMUTHS:
        anchors = candidates((azimuth,), (AZIMUTH_LABEL_ALTITUDE_DEG,))
        if anchors:
            place_label(
                f"{azimuth}{DEGREE_SYMBOL}",
                "azimuth",
                azimuth,
                anchors,
                offsets=inward_offsets(*anchors[0]),
                anchor_altitude_deg=AZIMUTH_LABEL_ALTITUDE_DEG,
            )
    for text, azimuth in (("N", 0), ("E", 90), ("S", 180), ("O", 270)):
        # Los cardinales quedan más hacia el cénit que su número de azimut,
        # de modo que ambos se lean con claridad en el mismo radio.
        place_label(text, "cardinal", azimuth, candidates((azimuth,), (14, 18, 22, 26)))

    debug_pil = Image.fromarray(cv2.cvtColor(debug, cv2.COLOR_BGR2RGB)).convert("RGBA")
    transparent_pil = Image.fromarray(cv2.cvtColor(transparent, cv2.COLOR_BGRA2RGBA))
    debug_draw, transparent_draw = ImageDraw.Draw(debug_pil), ImageDraw.Draw(transparent_pil)
    for label in data["labels"]:
        font, position = fonts[label["type"]], (label["x"], label["y"])
        debug_draw.text(position, label["text"], font=font, fill=tuple(style["text_fill_rgba"]), stroke_width=style["outline_width_px"], stroke_fill=tuple(style["outline_fill_rgba"]))
        transparent_draw.text(position, label["text"], font=font, fill=tuple(style["text_fill_rgba"]), stroke_width=style["outline_width_px"], stroke_fill=tuple(style["outline_fill_rgba"]))

    debug_bgr = cv2.cvtColor(np.asarray(debug_pil.convert("RGB")), cv2.COLOR_RGB2BGR)
    cv2.circle(debug_bgr, (int(round(center_x)), int(round(center_y))), int(round(radius)), (0, 255, 0), 2, cv2.LINE_AA)
    cv2.drawMarker(debug_bgr, (int(round(center_x)), int(round(center_y))), (0, 255, 0), cv2.MARKER_CROSS, 28, 2)
    cv2.drawMarker(debug_bgr, (int(round(zenith_x)), int(round(zenith_y))), (0, 255, 255), cv2.MARKER_TILTED_CROSS, 28, 2)
    cv2.arrowedLine(debug_bgr, (int(round(center_x)), int(round(center_y))), (int(round(zenith_x)), int(round(zenith_y))), (0, 255, 255), 2, tipLength=.12)

    preview = Image.alpha_composite(Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)).convert("RGBA"), transparent_pil)
    cv2.imwrite(str(out / "grid_overlay.png"), debug_bgr)
    cv2.imwrite(str(out / "grid_overlay_debug.png"), debug_bgr)
    transparent_pil.save(out / "grid_overlay_transparent.png")
    preview.convert("RGB").save(out / "grid_overlay_preview.png")
    (out / "grid_overlay.svg").write_text(_svg_document(data), encoding="utf-8")
    (out / "grid_overlay.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data
