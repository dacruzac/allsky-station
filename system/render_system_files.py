#!/usr/bin/env python3
"""Generar unidades systemd y logrotate para la ruta local, sin instalarlas."""
from __future__ import annotations

import argparse
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--service-user", required=True, help="usuario Linux del servicio")
    parser.add_argument("--python", default="/usr/bin/python3")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "runtime" / "generated")
    return parser.parse_args()


def render(source: Path, destination: Path, project_root: str, user: str, python: str) -> None:
    text = source.read_text(encoding="utf-8")
    text = text.replace("@PROJECT_ROOT@", project_root)
    text = text.replace("@SERVICE_USER@", user)
    text = text.replace("@PYTHON@", python)
    destination.write_text(text, encoding="utf-8")


def main() -> int:
    args = parse_args()
    destination = args.output.expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    project_root = args.project_root.expanduser().resolve().as_posix()
    if any(character.isspace() for character in project_root + args.python):
        raise ValueError("Las rutas de systemd/cron no pueden contener espacios")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*[$]?", args.service_user):
        raise ValueError("--service-user no es un usuario Linux válido")
    sources = [
        ROOT / "estacion-allsky.service.example",
        ROOT / "estacion-allsky-logrotate.conf",
        PROJECT_ROOT / "grafana_cloud" / "systemd" / "grafana-cloud-observatory.service",
        PROJECT_ROOT / "grafana_cloud" / "systemd" / "grafana-cloud-images.service",
    ]
    for source in sources:
        if source.is_file():
            name = source.name.removesuffix(".example")
            target = destination / name
            render(source, target, project_root, args.service_user, args.python)
            print(target)
    print("Revise los archivos antes de copiarlos a /etc.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
