#!/usr/bin/env python3
"""Detectar archivos privados, credenciales y datos pesados antes de publicar."""
from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROHIBITED_PATHS = {
    "configuracion/estacion-allsky.env",
    "grafana_cloud/config/grafana_cloud.env",
    "grafana_cloud/config/images.env",
    "grafana_cloud/config/rclone.conf",
    "grafana_cloud/config/rclone_images.conf",
}
PROHIBITED_SUFFIXES = {
    ".mp4", ".h264", ".mkv", ".avi", ".mov", ".fits", ".fit", ".fts",
    ".npy", ".npz", ".pyc", ".pyo", ".log", ".pem", ".key", ".p12", ".pfx",
}
PROHIBITED_BASENAMES = {"calibration.json", "pixel_geometry.py", "science_mask.png", ".env"}
IGNORED_PARTS = {".git", ".venv", "__pycache__", ".pytest_cache", "runtime"}
PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
PRIVATE_IP = re.compile(r"(?<!\d)(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?!\d)")
STATION_SPECIFIC = re.compile(
    r"g[aá]ldar|gran\s+canaria|atlantic/canary|astroberry|observatorio[-_ ]allsky[-_ ]galdar",
    re.IGNORECASE,
)
LINUX_HOME = re.compile(r"/home/(?!USUARIO\b|user\b|your-user\b)[A-Za-z0-9._-]+", re.IGNORECASE)
WINDOWS_HOME = re.compile(r"[A-Za-z]:\\Users\\(?!Usuario\\|User\\|example\\)[^\\\s]+", re.IGNORECASE)
LOCAL_ID_ASSIGNMENT = re.compile(r"(?im)^\s*(?:SSID|HOSTNAME|MACHINE_NAME)\s*=\s*([^#\s].*)$")
OBSERVATIONAL_NAME = re.compile(r"20\d{6}[_-]\d{6}.*\.(?:jpe?g|png|mp4|h264|fits?)$", re.IGNORECASE)
SECRET_ASSIGNMENT = re.compile(
    r"(?m)^[ \t]*(?:export[ \t]+)?[A-Z0-9_]*(?:TOKEN|PASSWORD|PASSWD|SECRET|API_KEY|ACCESS_KEY)[A-Z0-9_]*[ \t]*=[ \t]*([^#\s].*)$"
)
PLACEHOLDERS = {"change-me", "changeme", "example", "your-token", "token-aqui", "placeholder", ""}


def scan() -> list[str]:
    findings: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in IGNORED_PARTS for part in path.parts):
            continue
        if path.resolve() == Path(__file__).resolve():
            continue
        relative = path.relative_to(ROOT).as_posix()
        if relative in PROHIBITED_PATHS:
            findings.append(f"archivo local prohibido: {relative}")
        if path.name.lower() in PROHIBITED_BASENAMES:
            findings.append(f"artefacto de calibración/configuración prohibido: {relative}")
        if path.suffix.lower() in PROHIBITED_SUFFIXES:
            findings.append(f"tipo de archivo prohibido: {relative}")
        if OBSERVATIONAL_NAME.search(path.name):
            findings.append(f"posible observación por nombre: {relative}")
        if path.stat().st_size > 2 * 1024 * 1024:
            findings.append(f"archivo mayor de 2 MiB: {relative}")
        if path.stat().st_size > 2 * 1024 * 1024:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if PRIVATE_KEY.search(text):
            findings.append(f"posible clave privada: {relative}")
        if PRIVATE_IP.search(text):
            findings.append(f"IP privada fija: {relative}")
        if STATION_SPECIFIC.search(text):
            findings.append(f"identificador de la instalación original: {relative}")
        if LINUX_HOME.search(text) or WINDOWS_HOME.search(text):
            findings.append(f"posible ruta personal: {relative}")
        if LOCAL_ID_ASSIGNMENT.search(text):
            findings.append(f"SSID/hostname fijo: {relative}")
        for match in SECRET_ASSIGNMENT.finditer(text):
            value = match.group(1).strip().strip('"').strip("'").lower()
            if value not in PLACEHOLDERS and not value.startswith(("$", "<", "your_")):
                findings.append(f"posible secreto no vacío: {relative}:{text[:match.start()].count(chr(10)) + 1}")
    return sorted(set(findings))


def main() -> int:
    findings = scan()
    if findings:
        for finding in findings:
            print(f"ERROR: {finding}", file=sys.stderr)
        return 1
    print("Comprobación pública superada: no se detectaron archivos o secretos prohibidos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
