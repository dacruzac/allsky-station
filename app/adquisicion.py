"""Entrada de adquisición compatible con la nueva estructura de noches."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from estacion_allsky.main import run as hardware_run
from app import config
from app.modules.logging_utils import get_logger


def main() -> int:
    if not config.ENABLE_ACQUISITION:
        get_logger("adquisicion", "adquisicion.log").info("Adquisición desactivada por configuración")
        return 0
    hardware_run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
