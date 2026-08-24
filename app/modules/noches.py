"""Definición de noches observacionales y rutas autocontenidas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app import config


def timezone() -> ZoneInfo:
    return ZoneInfo(config.TIMEZONE)


def normalize_datetime(value: datetime | None = None) -> datetime:
    value = value or datetime.now(timezone())
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone())
    return value.astimezone(timezone())


def night_id_for_datetime(value: datetime | None = None) -> str:
    value = normalize_datetime(value)
    if value.hour < config.NIGHT_START_HOUR:
        value -= timedelta(days=1)
    return value.date().isoformat()


def parse_night_id(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def night_window(night_id: str) -> tuple[datetime, datetime]:
    start_date = parse_night_id(night_id)
    start = datetime.combine(start_date, time(config.NIGHT_START_HOUR), tzinfo=timezone())
    return start, start + timedelta(days=1) - timedelta(seconds=1)


@dataclass(frozen=True)
class NightPaths:
    night_id: str
    root: Path
    data: Path
    images: Path
    products: Path

    @property
    def csv_path(self) -> Path:
        return self.data / f"datos_{self.night_id}.csv"

    @property
    def closed_marker(self) -> Path:
        return self.root / "noche_cerrada.ok"

    @property
    def gdrive_marker(self) -> Path:
        return self.root / "gdrive_verificado.ok"

    @property
    def graphs(self) -> Path:
        return self.products / "graficas"

    @property
    def meteor_candidates(self) -> Path:
        """Candidate products live beside data, images and normal products."""
        return self.root / config.METEOR_DETECTION_FOLDER_NAME

    @property
    def legacy_meteor_candidates(self) -> Path:
        return self.products / config.METEOR_DETECTION_FOLDER_NAME


def migrate_legacy_meteor_candidates(paths: NightPaths) -> bool:
    """Atomically move the former product subtree when the new path is free."""
    legacy = paths.legacy_meteor_candidates
    current = paths.meteor_candidates
    if not legacy.is_dir() or current.exists():
        return False
    legacy.replace(current)
    return True


def paths_for_night(night_id: str) -> NightPaths:
    day = parse_night_id(night_id)
    # Una carpeta por mes evita el nivel redundante ``AAAA/MM`` y mantiene
    # todas las noches de un mes juntas: ``observaciones/AAAA-MM/AAAA-MM-DD``.
    monthly_root = config.OBSERVATIONS_ROOT / f"{day:%Y-%m}" / night_id
    # Las observaciones históricas anteriores a la reorganización vivían
    # directamente bajo ``observaciones/AAAA-MM-DD``. Se mantienen accesibles
    # para regenerar sus productos sin alterar la ruta de las noches futuras.
    legacy_root = config.OBSERVATIONS_ROOT / night_id
    root = legacy_root if not monthly_root.exists() and legacy_root.exists() else monthly_root
    return NightPaths(night_id, root, root / "datos", root / "imagenes", root / "productos")


def ensure_night(night_id: str) -> NightPaths:
    paths = paths_for_night(night_id)
    for directory in (paths.data, paths.images, paths.products, paths.graphs):
        directory.mkdir(parents=True, exist_ok=True)
    update_current_link(paths)
    return paths


def update_current_link(paths: NightPaths) -> None:
    """Maintain observaciones/actual on Linux; harmless fallback on non-POSIX hosts."""
    link = config.OBSERVATIONS_ROOT / "actual"
    try:
        if link.is_symlink() or link.exists():
            if link.resolve() == paths.root.resolve():
                return
            link.unlink()
        link.symlink_to(paths.root, target_is_directory=True)
    except OSError:
        # Windows development normally lacks symlink privileges. Runtime paths
        # always resolve by date, so this never makes historical work depend on it.
        return


def list_nights() -> list[str]:
    if not config.OBSERVATIONS_ROOT.exists():
        return []
    found: list[str] = []
    for path in config.OBSERVATIONS_ROOT.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"):
        try:
            parse_night_id(path.name)
        except ValueError:
            continue
        found.append(path.name)
    return sorted(set(found))


def last_closed_night(now: datetime | None = None) -> str | None:
    now = normalize_datetime(now)
    candidates = [night for night in list_nights() if night_window(night)[1] < now]
    return candidates[-1] if candidates else None


def write_marker(path: Path, process: str, result: str, destination: str | None = None) -> None:
    lines = [
        f"created_at={datetime.now(timezone()).isoformat(timespec='seconds')}",
        f"process={process}",
        f"result={result}",
    ]
    if destination:
        lines.append(f"destination={destination}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def mark_closed_if_ready(night_id: str, now: datetime | None = None) -> bool:
    paths = paths_for_night(night_id)
    if paths.closed_marker.exists():
        return True
    if night_window(night_id)[1] >= normalize_datetime(now):
        return False
    if not paths.csv_path.is_file() or not paths.images.is_dir():
        return False
    write_marker(paths.closed_marker, "generar_productos_noche.py", "cycle_closed")
    return True
