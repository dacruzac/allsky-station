"""Entrada de línea de comandos para la rama de copia de seguridad."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config
from app.modules.backup import (
    backup_calibration,
    backup_code,
    backup_monthly_brightness,
    backup_night,
    recover_pending_nights,
)
from app.modules.noches import last_closed_night, night_id_for_datetime


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Copia observaciones del observatorio a Google Drive."
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--date", help="Noche YYYY-MM-DD")
    target.add_argument(
        "--current-night",
        action="store_true",
        help="Copia ligera de la noche actualmente abierta.",
    )
    target.add_argument("--last-closed-night", action="store_true")
    target.add_argument("--calibration", action="store_true")
    target.add_argument("--code-backup", action="store_true")
    target.add_argument(
        "--recover-pending",
        action="store_true",
        help="Recupera noches cerradas sin copia verificada en Google Drive.",
    )
    target.add_argument(
        "--monthly-brightness",
        action="store_true",
        help="Copia los CSV mensuales de brillo y resumen de estación.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Ejecuta rclone check y crea gdrive_verificado.ok.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.calibration:
        return backup_calibration(verify=args.verify)
    if args.code_backup:
        return backup_code(verify=args.verify)
    if args.monthly_brightness:
        return backup_monthly_brightness()
    if args.recover_pending:
        return recover_pending_nights()
    if args.current_night:
        return backup_night(
            night_id_for_datetime(),
            verify=False,
        )
    night = args.date
    if args.last_closed_night:
        night = last_closed_night()
    if not night:
        return 2
    if args.last_closed_night:
        return backup_night(
            night,
            verify=args.verify,
            timeout_seconds=config.GDRIVE_RECOVERY_TIMEOUT_SECONDS,
            retries=config.GDRIVE_RECOVERY_RETRIES,
        )
    return backup_night(night, verify=args.verify)


if __name__ == "__main__":
    raise SystemExit(main())
