"""Núcleo geométrico independiente para la calibración celeste all-sky.

Este módulo contiene únicamente la geometría de la cámara y no depende de
ningún calibrador previo ni del software operativo del observatorio.
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import cv2
import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation


TIMESTAMP_RE = re.compile(r"(?<!\d)(\d{8})_(\d{6})(?!\d)")
MODELS = ("equidistant", "equisolid", "orthographic", "stereographic", "polynomial")
DEFAULT_LATITUDE = float(os.environ.get("ALLSKY_CALIBRATION_LATITUDE", "0"))
DEFAULT_LONGITUDE = float(os.environ.get("ALLSKY_CALIBRATION_LONGITUDE", "0"))
DEFAULT_ELEVATION_M = float(os.environ.get("ALLSKY_CALIBRATION_ELEVATION_M", "0"))
DEFAULT_TIMEZONE = os.environ.get("ALLSKY_CALIBRATION_TIMEZONE", "UTC")


def timestamp_from_path(path: str, timezone: str) -> datetime:
    match = TIMESTAMP_RE.search(Path(path).name)
    if not match:
        raise ValueError(f"El nombre no contiene YYYYMMDD_HHMMSS: {path}")
    naive = datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")
    return naive.replace(tzinfo=ZoneInfo(timezone))


def calibrate_fisheye_geometry(image_path: str, initial: dict | None = None) -> dict | None:
    """Mide el círculo fisheye en una imagen final sin modificarla."""
    image = cv2.imread(image_path)
    if image is None:
        raise ValueError(f"No se pudo leer la imagen final: {image_path}")
    height, width = image.shape[:2]
    initial = initial or {}
    cx = int(round(initial.get("center_x", width / 2)))
    cy = int(round(initial.get("center_y", height / 2)))
    radius = int(round(initial.get("radius_px", min(width, height) / 2)))
    window = "Ajustar círculo fisheye final"
    cv2.namedWindow(window, cv2.WINDOW_NORMAL)
    cv2.createTrackbar("center_x", window, max(0, min(width - 1, cx)), width - 1, lambda _v: None)
    cv2.createTrackbar("center_y", window, max(0, min(height - 1, cy)), height - 1, lambda _v: None)
    cv2.createTrackbar("radius_px", window, max(1, min(max(width, height), radius)), max(width, height), lambda _v: None)
    state = {"scale": min(1.0, 1500 / width)}

    def click(event, x, y, _flags, _data):
        if event == cv2.EVENT_LBUTTONDOWN:
            cv2.setTrackbarPos("center_x", window, int(max(0, min(width - 1, x / state["scale"]))))
            cv2.setTrackbarPos("center_y", window, int(max(0, min(height - 1, y / state["scale"]))))

    cv2.setMouseCallback(window, click)
    while True:
        cx = cv2.getTrackbarPos("center_x", window)
        cy = cv2.getTrackbarPos("center_y", window)
        radius = max(1, cv2.getTrackbarPos("radius_px", window))
        view = image.copy()
        cv2.circle(view, (cx, cy), radius, (0, 255, 0), 2, cv2.LINE_AA)
        cv2.drawMarker(view, (cx, cy), (0, 0, 255), cv2.MARKER_CROSS, 30, 2)
        cv2.putText(view, f"center_x={cx}  center_y={cy}  radius_px={radius}", (20, 35), cv2.FONT_HERSHEY_SIMPLEX, .65, (0, 255, 0), 2, cv2.LINE_AA)
        cv2.putText(view, "clic: mover centro | sliders: ajuste fino | +/-: zoom | Enter/S: confirmar | Q/Esc: cancelar", (20, 62), cv2.FONT_HERSHEY_SIMPLEX, .45, (0, 255, 0), 1, cv2.LINE_AA)
        scale = state["scale"]
        cv2.imshow(window, cv2.resize(view, None, fx=scale, fy=scale) if scale != 1 else view)
        key = cv2.waitKeyEx(30)
        if key in (ord("+"), ord("=")):
            state["scale"] = min(3.0, state["scale"] * 1.25)
        elif key in (ord("-"), ord("_")):
            state["scale"] = max(0.15, state["scale"] / 1.25)
        elif key in (13, 10, ord("s"), ord("S")):
            cv2.destroyWindow(window)
            return {"center_x": float(cx), "center_y": float(cy), "radius_px": float(radius), "image_path": image_path, "image_width": width, "image_height": height}
        elif key in (27, ord("q"), ord("Q")):
            cv2.destroyWindow(window)
            return None


def horizontal_vector(az_deg, alt_deg):
    az, alt = np.deg2rad(az_deg), np.deg2rad(alt_deg)
    return np.column_stack((np.cos(alt) * np.sin(az), np.cos(alt) * np.cos(az), np.sin(alt)))


def radial(theta, scale, model, k3=0.0):
    if model == "equidistant":
        return scale * theta
    if model == "equisolid":
        return 2 * scale * np.sin(theta / 2)
    if model == "orthographic":
        return scale * np.sin(theta)
    if model == "stereographic":
        return 2 * scale * np.tan(theta / 2)
    return scale * (theta + k3 * theta**3)


def predict(params, world, model, mirrored):
    cx, cy, scale = params[:3]
    q = Rotation.from_rotvec(params[3:6]).apply(world)
    theta = np.arccos(np.clip(q[:, 2], -1, 1))
    planar = np.hypot(q[:, 0], q[:, 1])
    unit_x = np.divide(q[:, 0], planar, out=np.zeros_like(planar), where=planar > 1e-10)
    unit_y = np.divide(q[:, 1], planar, out=np.zeros_like(planar), where=planar > 1e-10)
    k3 = params[6] if model == "polynomial" else 0.0
    radius = radial(theta, scale, model, k3)
    return np.column_stack((cx + radius * unit_x, cy + (-1 if mirrored else 1) * radius * unit_y))


def _residuals(params, world, observed, model, mirrored, weights=None):
    values = predict(params, world, model, mirrored) - observed
    if weights is not None:
        values = values * np.sqrt(np.asarray(weights, dtype=float))[:, None]
    return values.ravel()


def _initial_rotations():
    rotations = [Rotation.from_euler("z", yaw, degrees=True) for yaw in (0, 90, 180, 270)]
    rotations += [Rotation.from_rotvec(np.deg2rad(10) * np.array([math.cos(math.radians(direction)), math.sin(math.radians(direction)), 0])) for direction in (0, 90, 180, 270)]
    return rotations


def fit_model(world, observed, width, height, model, mirrored, center_x, center_y, fit_center=False, center_max_shift=30.0, weights=None):
    best = None
    count = (6 if fit_center else 4) + (1 if model == "polynomial" else 0)
    shift = float(center_max_shift) if fit_center else 1e-6
    lower = [center_x-shift, center_y-shift, 100, -math.inf, -math.inf, -math.inf] + ([-0.5] if model == "polynomial" else [])
    upper = [center_x+shift, center_y+shift, max(width, height) * 10, math.inf, math.inf, math.inf] + ([0.5] if model == "polynomial" else [])
    for rotation in _initial_rotations():
        base = [center_x, center_y, min(width, height) * 0.65, *rotation.as_rotvec()]
        if model == "polynomial":
            base += [0.0]
        result = least_squares(_residuals, base, bounds=(lower, upper), args=(world, observed, model, mirrored, weights), loss="soft_l1", f_scale=3.0, max_nfev=500)
        rss = float(np.sum(_residuals(result.x, world, observed, model, mirrored, weights) ** 2))
        if best is None or rss < best[0]:
            best = (rss, result.x, result)
    rss, params, result = best
    n = observed.shape[0] * 2
    bic = n * math.log(max(rss / n, 1e-12)) + count * math.log(n)
    return {"model": model, "mirrored": mirrored, "params": params, "rss": rss, "bic": bic, "success": result.success, "number_of_parameters": count, "message": result.message}


def diagnostics(solution):
    params, model, mirrored = solution["params"], solution["model"], solution["mirrored"]
    center = predict(params, horizontal_vector(np.array([0.0]), np.array([90.0])), model, mirrored)[0]
    north = predict(params, horizontal_vector(np.array([0.0]), np.array([89.8])), model, mirrored)[0] - center
    east = predict(params, horizontal_vector(np.array([90.0]), np.array([89.8])), model, mirrored)[0] - center
    north_angle = (math.degrees(math.atan2(north[0], -north[1])) + 360) % 360
    screen_cross = north[0] * east[1] - north[1] * east[0]
    optical_axis_world = Rotation.from_rotvec(params[3:6]).inv().apply([0, 0, 1])
    tilt_azimuth = (math.degrees(math.atan2(optical_axis_world[0], optical_axis_world[1])) + 360) % 360
    return {
        "optical_axis_pixel_x": float(center[0]), "optical_axis_pixel_y": float(center[1]),
        "north_angle_in_image_deg": north_angle,
        "north_angle_convention": "0=parte superior, 90=derecha, positivo horario",
        "azimuth_increases": "clockwise" if screen_cross > 0 else "counterclockwise",
        "image_mirrored": bool(mirrored),
        "tilt_magnitude_deg": float(math.degrees(math.acos(np.clip(optical_axis_world[2], -1, 1)))),
        "tilt_direction_azimuth_deg": tilt_azimuth,
    }


def pixel_to_world(params, x, y, model, mirrored, max_radius):
    dx, dy = float(x)-params[0], (float(y)-params[1]) * (-1 if mirrored else 1)
    radius = math.hypot(dx, dy)
    if radius > max_radius + 1e-6:
        return None
    k3 = params[6] if model == "polynomial" else 0.0
    lo, hi = 0.0, math.pi / 2
    if radius > radial(hi, params[2], model, k3) + 1e-6:
        return None
    for _ in range(70):
        mid = (lo + hi) / 2
        if radial(mid, params[2], model, k3) < radius:
            lo = mid
        else:
            hi = mid
    theta = (lo + hi) / 2
    q = np.array([0., 0., 1.]) if radius < 1e-10 else np.array([math.sin(theta)*dx/radius, math.sin(theta)*dy/radius, math.cos(theta)])
    return Rotation.from_rotvec(params[3:6]).inv().apply(q)


def angular_distance_deg(a, b):
    return math.degrees(math.acos(np.clip(float(np.dot(a, b)), -1, 1)))


def metric_summary(errors_px, errors_deg):
    def values(errors):
        errors = np.asarray(errors, dtype=float)
        errors = errors[np.isfinite(errors)]
        if not len(errors):
            return {"rms": None, "median": None, "p90": None, "max": None}
        return {"rms": float(math.sqrt(np.mean(np.square(errors)))), "median": float(np.median(errors)), "p90": float(np.percentile(errors, 90)), "max": float(np.max(errors))}
    return {"px": values(errors_px), "deg": values(errors_deg)}


def write_module(path: Path, solution: dict) -> None:
    matrix = Rotation.from_rotvec(solution["params"][3:6]).as_matrix().tolist()
    p = solution["params"]
    text = f'''"""Solución geométrica celeste exportada. No es configuración de producción."""
import math
import numpy as np

MODEL = {solution["model"]!r}
MIRRORED = {solution["mirrored"]!r}
CX, CY, SCALE = {p[0]!r}, {p[1]!r}, {p[2]!r}
FISHEYE_RADIUS_PX = {solution["fisheye_radius_px"]!r}
K3 = {(p[6] if len(p) > 6 else 0.0)!r}
R_WORLD_TO_CAMERA = np.array({matrix!r})

def _radius(theta):
    if MODEL == "equidistant": return SCALE * theta
    if MODEL == "equisolid": return 2 * SCALE * math.sin(theta / 2)
    if MODEL == "orthographic": return SCALE * math.sin(theta)
    if MODEL == "stereographic": return 2 * SCALE * math.tan(theta / 2)
    return SCALE * (theta + K3 * theta**3)

def _theta_from_radius(radius):
    if radius > FISHEYE_RADIUS_PX or radius > _radius(math.pi / 2):
        raise ValueError("Píxel fuera del dominio válido de la calibración")
    lo, hi = 0.0, math.radians(179.0)
    for _ in range(70):
        mid = (lo + hi) / 2
        if _radius(mid) < radius: lo = mid
        else: hi = mid
    return (lo + hi) / 2

def horizontal_to_pixel(azimuth_deg, altitude_deg):
    az, alt = math.radians(azimuth_deg), math.radians(altitude_deg)
    world = np.array([math.cos(alt)*math.sin(az), math.cos(alt)*math.cos(az), math.sin(alt)])
    q = R_WORLD_TO_CAMERA @ world
    theta = math.acos(max(-1.0, min(1.0, q[2])))
    planar = math.hypot(q[0], q[1])
    if planar < 1e-12: return float(CX), float(CY)
    radius = _radius(theta)
    x = float(CX + radius*q[0]/planar)
    y = float(CY + (-1 if MIRRORED else 1)*radius*q[1]/planar)
    if math.hypot(x-CX, y-CY) > FISHEYE_RADIUS_PX:
        raise ValueError("Coordenada horizontal fuera del campo calibrado")
    return x, y

def pixel_to_horizontal(x, y):
    dx, dy = float(x)-CX, (float(y)-CY)*(-1 if MIRRORED else 1)
    radius = math.hypot(dx, dy)
    theta = _theta_from_radius(radius)
    q = np.array([0.0, 0.0, 1.0]) if radius < 1e-12 else np.array([math.sin(theta)*dx/radius, math.sin(theta)*dy/radius, math.cos(theta)])
    world = R_WORLD_TO_CAMERA.T @ q
    azimuth = math.degrees(math.atan2(world[0], world[1])) % 360.0
    altitude = math.degrees(math.asin(max(-1.0, min(1.0, world[2]))))
    return azimuth, altitude
'''
    path.write_text(text, encoding="utf-8")


def evaluate_solution(solution, world, observed, fisheye_radius_px):
    predicted = predict(solution["params"], world, solution["model"], solution["mirrored"])
    dxdy = predicted - observed
    errors_px = np.linalg.norm(dxdy, axis=1)
    errors_deg = []
    for pixel, truth in zip(observed, world):
        inferred = pixel_to_world(solution["params"], pixel[0], pixel[1], solution["model"], solution["mirrored"], fisheye_radius_px)
        errors_deg.append(float("nan") if inferred is None else angular_distance_deg(inferred, truth))
    return predicted, dxdy, errors_px, np.asarray(errors_deg)


def _draw_polyline(image, points, color, thickness=1):
    valid = [tuple(np.rint(point).astype(int)) for point in points if np.all(np.isfinite(point))]
    if len(valid) > 1:
        cv2.polylines(image, [np.asarray(valid, np.int32)], False, color, thickness, cv2.LINE_AA)


def create_base_overlay(out, image_path, solution, geometry):
    """Dibuja la base de diagnóstico con la geometría final seleccionada."""
    image = cv2.imread(str(image_path))
    if image is None:
        raise ValueError(f"No se pudo leer imagen para overlay: {image_path}")
    params, model, mirrored = solution["params"], solution["model"], solution["mirrored"]
    base = image.copy()
    c = (int(round(geometry["center_x"])), int(round(geometry["center_y"])))
    cv2.circle(base, c, int(round(geometry["radius_px"])), (0, 255, 0), 2)
    cv2.drawMarker(base, c, (0, 255, 0), cv2.MARKER_CROSS, 24, 2)
    zenith = predict(params, horizontal_vector(np.array([0.]), np.array([90.])), model, mirrored)[0]
    z = tuple(np.rint(zenith).astype(int))
    cv2.drawMarker(base, z, (0, 255, 255), cv2.MARKER_TILTED_CROSS, 24, 2)
    cv2.arrowedLine(base, c, z, (0, 255, 255), 2, tipLength=.12)
    for azimuth in range(0, 360, 30):
        alts = np.linspace(0, 90, 91)
        _draw_polyline(base, predict(params, horizontal_vector(np.full_like(alts, azimuth), alts), model, mirrored), (120, 120, 120))
    for altitude in range(15, 90, 15):
        azimuths = np.linspace(0, 360, 241)
        _draw_polyline(base, predict(params, horizontal_vector(azimuths, np.full_like(azimuths, altitude)), model, mirrored), (120, 120, 120))
    for label, azimuth in (("N", 0), ("E", 90), ("S", 180), ("O", 270)):
        point = predict(params, horizontal_vector(np.array([azimuth]), np.array([0.])), model, mirrored)[0]
        if np.linalg.norm(point - np.array(c)) <= geometry["radius_px"]:
            cv2.putText(base, label, tuple(np.rint(point).astype(int)), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.imwrite(str(Path(out) / "grid_overlay.png"), base)
    return base


def generate_grid_overlay_exports(out, image_path, solution, geometry, diagnostic):
    """Generate UTF-8 grid products from the saved winning calibration."""
    from grid_overlay import generate_grid_overlay_exports as render_grid_overlay
    return render_grid_overlay(out, image_path, solution, geometry, diagnostic)
