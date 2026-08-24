#!/usr/bin/env python3
"""Instalar o actualizar únicamente las tareas cron de Estacion_AllSky."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "estacion-allsky.cron"
DEFAULT_PROJECT_ROOT = ROOT.parent
BEGIN = "# >>> Estacion_AllSky (gestionado automaticamente) >>>"
END = "# <<< Estacion_AllSky <<<"
MANAGED_NAMES = (
    "backup_gdrive.py",
    "generar_timelapse_nocturno.py",
    "detectar_meteoros.py",
    "generar_brillo_nocturno.py",
    "generar_productos_noche.py",
    "limpiar_retencion.py",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="instalar el crontab resultante")
    parser.add_argument("--project-root", type=Path, default=DEFAULT_PROJECT_ROOT)
    parser.add_argument("--python", default="/usr/bin/python3", help="intérprete usado por cron")
    return parser.parse_args()


def current_crontab() -> str:
    result = subprocess.run(["crontab", "-l"], text=True, capture_output=True, check=False)
    if result.returncode == 0:
        return result.stdout
    if "no crontab" in result.stderr.lower():
        return ""
    raise RuntimeError(result.stderr.strip() or "No se pudo leer el crontab actual.")


def remove_previous_station_jobs(text: str) -> str:
    kept: list[str] = []
    inside_block = False
    for line in text.splitlines():
        if line == BEGIN:
            inside_block = True
            continue
        if line == END:
            inside_block = False
            continue
        if inside_block or any(name in line for name in MANAGED_NAMES):
            continue
        kept.append(line)
    return "\n".join(kept).rstrip()


def build_crontab(previous: str, station_jobs: str) -> str:
    base = remove_previous_station_jobs(previous)
    block = f"{BEGIN}\n{station_jobs.strip()}\n{END}"
    return f"{base}\n\n{block}\n" if base else f"{block}\n"


def main() -> int:
    args = parse_args()
    if not SOURCE.is_file():
        print(f"ERROR: no existe {SOURCE}", file=sys.stderr)
        return 2
    try:
        project_root = args.project_root.expanduser().resolve().as_posix()
        if any(character.isspace() for character in project_root + args.python):
            raise ValueError("Las rutas usadas por cron no pueden contener espacios")
        station_jobs = SOURCE.read_text(encoding="utf-8")
        station_jobs = station_jobs.replace("@PROJECT_ROOT@", project_root)
        station_jobs = station_jobs.replace("@PYTHON@", args.python)
        result = build_crontab(current_crontab(), station_jobs)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    if not args.apply:
        print(result, end="")
        print("\nSimulación: ejecute con --apply para instalar estas tareas.")
        return 0
    installed = subprocess.run(["crontab", "-"], input=result, text=True, capture_output=True, check=False)
    if installed.returncode != 0:
        print(f"ERROR: {installed.stderr.strip() or 'No se pudo instalar el crontab.'}", file=sys.stderr)
        return 1
    print("Crontab de Estacion_AllSky actualizado. Las demás tareas se han conservado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
