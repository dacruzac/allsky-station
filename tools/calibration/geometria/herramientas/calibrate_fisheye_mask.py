import argparse
import sys
from pathlib import Path

import cv2


# El código operativo vive en la raíz del mismo clon público.
PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import config


WINDOW_NAME = "Calibracion mascara fisheye"
SLOW_STEP = 1
FAST_STEP = 10


def clamp_radius(radius):
    """Keep the mask radius positive."""
    return max(1, int(radius))


def draw_overlay(image, center_x, center_y, radius):
    """Return a copy of the image with the calibration circle overlaid."""
    preview = image.copy()
    center = (int(center_x), int(center_y))
    radius = clamp_radius(radius)

    cv2.circle(preview, center, radius, (0, 255, 0), thickness=2)
    cv2.drawMarker(
        preview,
        center,
        (0, 0, 255),
        markerType=cv2.MARKER_CROSS,
        markerSize=24,
        thickness=2,
    )

    text = (
        f"X={int(center_x)} Y={int(center_y)} R={radius} | "
        "Flechas: mover | WAXD: mover rapido | +/-: radio | S: imprimir | Q: salir"
    )
    cv2.putText(
        preview,
        text,
        (20, 35),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (0, 255, 0),
        2,
        cv2.LINE_AA,
    )
    return preview


def print_values(center_x, center_y, radius):
    """Print final mask values ready to paste into config.py."""
    print()
    print("Valores para el perfil estacion-allsky.env:")
    print("ESTACION_ALLSKY_ENABLE_FISHEYE_MASK=true")
    print(f"ESTACION_ALLSKY_FISHEYE_MASK_CENTER_X={int(center_x)}")
    print(f"ESTACION_ALLSKY_FISHEYE_MASK_CENTER_Y={int(center_y)}")
    print(f"ESTACION_ALLSKY_FISHEYE_MASK_RADIUS={clamp_radius(radius)}")
    print()


def initial_values(image):
    """Return initial center and radius values for the calibration window."""
    height, width = image.shape[:2]
    center_x = config.FISHEYE_MASK_CENTER_X
    center_y = config.FISHEYE_MASK_CENTER_Y
    radius = config.FISHEYE_MASK_RADIUS

    if center_x is None or center_x <= 0:
        center_x = width // 2

    if center_y is None or center_y <= 0:
        center_y = height // 2

    if radius is None or radius <= 0:
        radius = min(width, height) // 2

    return int(center_x), int(center_y), clamp_radius(radius)


def calibrate(image_path):
    """Open an interactive OpenCV window to calibrate the fisheye mask."""
    image = cv2.imread(image_path)

    if image is None:
        print(f"No se pudo leer la imagen: {image_path}")
        return 1

    center_x, center_y, radius = initial_values(image)
    cv2.namedWindow(WINDOW_NAME, cv2.WINDOW_NORMAL)

    while True:
        preview = draw_overlay(image, center_x, center_y, radius)
        cv2.imshow(WINDOW_NAME, preview)
        key = cv2.waitKeyEx(0)

        if key in (ord("q"), ord("Q"), 27):
            break

        if key in (ord("s"), ord("S")):
            print_values(center_x, center_y, radius)
            break

        if key in (ord("+"), ord("=")):
            radius += SLOW_STEP
        elif key in (ord("-"), ord("_")):
            radius -= SLOW_STEP
        elif key in (ord("r"), ord("R")):
            radius += FAST_STEP
        elif key in (ord("f"), ord("F")):
            radius -= FAST_STEP
        elif key in (81, 2424832):
            center_x -= SLOW_STEP
        elif key in (83, 2555904):
            center_x += SLOW_STEP
        elif key in (82, 2490368):
            center_y -= SLOW_STEP
        elif key in (84, 2621440):
            center_y += SLOW_STEP
        elif key in (ord("a"), ord("A")):
            center_x -= FAST_STEP
        elif key in (ord("d"), ord("D")):
            center_x += FAST_STEP
        elif key in (ord("w"), ord("W")):
            center_y -= FAST_STEP
        elif key in (ord("x"), ord("X")):
            center_y += FAST_STEP

        radius = clamp_radius(radius)

    cv2.destroyAllWindows()
    return 0


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Calibra la mascara circular del objetivo fisheye."
    )
    parser.add_argument(
        "image",
        help="Ruta de una imagen de ejemplo.",
    )
    return parser.parse_args()


def main():
    """Run the fisheye mask calibration tool."""
    args = parse_args()
    return calibrate(args.image)


if __name__ == "__main__":
    sys.exit(main())
