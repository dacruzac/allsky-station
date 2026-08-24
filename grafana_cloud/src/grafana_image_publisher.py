#!/usr/bin/env python3
"""Publica imágenes All-Sky en R2 para paneles de Grafana."""
from __future__ import annotations

import argparse, json, logging, os, re, shutil, subprocess, sys, time
from dataclasses import dataclass
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MODULE = Path(__file__).resolve().parents[1]
STAMP = re.compile(r"(?<!\d)(20\d{6})[_-](\d{6})(?!\d)")

@dataclass(frozen=True)
class Config:
    observations_root: Path; bucket: str; endpoint: str; public: str; interval: int; hours: int; slot_minutes: int; width: int; quality: int; log: Path; log_bytes: int; log_backups: int; timezone: ZoneInfo

def env_file(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1); values[key.strip()] = value.strip()
    return values

def config(path: Path) -> tuple[Config | None, list[str]]:
    if not path.is_file(): return None, [f"No existe la configuracion: {path}"]
    v = env_file(path); required = ["R2_BUCKET", "R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_PUBLIC_BASE_URL"]
    errors = [f"Falta {key}" for key in required if not v.get(key)]
    if v.get("GRAFANA_IMAGES_ENABLED", "false").lower() != "true": errors.append("GRAFANA_IMAGES_ENABLED debe ser true para publicar")
    try:
        default_project_root = str(Path(__file__).resolve().parents[2])
        project_root = Path(v.get("OBSERVATORY_PROJECT_ROOT", default_project_root))
        observations_root = Path(v.get("OBSERVATORY_OBSERVATIONS_ROOT", project_root.parent / "observaciones"))
        c = Config(observations_root, v.get("R2_BUCKET", ""), v.get("R2_ENDPOINT", ""), v.get("R2_PUBLIC_BASE_URL", "").rstrip("/"), int(v.get("PUBLISH_INTERVAL_SECONDS", "120")), int(v.get("HISTORY_HOURS", "24")), int(v.get("HISTORY_INTERVAL_MINUTES", "30")), int(v.get("IMAGE_MAX_WIDTH", "1200")), int(v.get("JPEG_QUALITY", "82")), MODULE / "logs" / "grafana_images.log", int(v.get("LOG_MAX_BYTES", "1048576")), int(v.get("LOG_BACKUP_COUNT", "5")), ZoneInfo(v.get("OBSERVATORY_TIMEZONE", "UTC")))
        if c.interval < 30 or c.hours < 1 or c.slot_minutes < 5 or c.width < 320 or not c.public.startswith("https://"): errors.append("Intervalos, ancho o URL publica no validos")
    except ValueError: return None, errors + ["Los valores numericos no son validos"]
    except ZoneInfoNotFoundError: return None, errors + ["OBSERVATORY_TIMEZONE no es una zona IANA valida"]
    return c, errors

def logger(c: Config) -> logging.Logger:
    c.log.parent.mkdir(parents=True, exist_ok=True); log = logging.getLogger("grafana_images"); log.handlers.clear(); log.setLevel(logging.INFO); log.propagate = False
    h = RotatingFileHandler(c.log, maxBytes=c.log_bytes, backupCount=c.log_backups, encoding="utf-8"); h.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")); log.addHandler(h)
    out = logging.StreamHandler(); out.setFormatter(logging.Formatter("%(levelname)s | %(message)s")); log.addHandler(out); return log

def image_time(path: Path, timezone: ZoneInfo) -> datetime:
    match = STAMP.search(path.stem)
    if match:
        return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S").replace(tzinfo=timezone)
    return datetime.fromtimestamp(path.stat().st_mtime, timezone)

def images(root: Path, now: datetime, timezone: ZoneInfo) -> list[tuple[datetime, Path]]:
    found = []
    for offset in range(0, 4):
        day = (now - timedelta(days=offset)).date(); directory = root / f"{day:%Y-%m}" / day.isoformat() / "imagenes"
        if directory.is_dir():
            for item in directory.iterdir():
                if item.suffix.lower() in (".jpg", ".jpeg") and item.is_file():
                    try: found.append((image_time(item, timezone), item))
                    except OSError: pass
    return sorted(found)

def make_jpeg(source: Path, output: Path, width: int, quality: int) -> bool:
    try:
        from PIL import Image
        with Image.open(source) as image:
            image = image.convert("RGB")
            if image.width > width:
                image.thumbnail((width, 100000), Image.Resampling.LANCZOS)
            output.parent.mkdir(parents=True, exist_ok=True); image.save(output, "JPEG", quality=quality, optimize=True)
        return True
    except Exception as exc:
        print(f"ERROR: no se pudo preparar {source.name}: {exc}", file=sys.stderr); return False

def state_path() -> Path: return MODULE / "state" / "images" / "cursor.json"
def load_state() -> dict:
    try: return json.loads(state_path().read_text(encoding="utf-8"))
    except Exception: return {"objects": {}}
def save_state(data: dict) -> None:
    path = state_path(); path.parent.mkdir(parents=True, exist_ok=True); tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(data, indent=2), encoding="utf-8"); os.replace(tmp, path)

def rclone(c: Config, local: Path, key: str, dry: bool, log: logging.Logger) -> bool:
    if dry: log.info("Seco: se publicaria %s", key); return True
    binary = shutil.which("rclone")
    if not binary: log.error("rclone no esta instalado; no se publica nada."); return False
    conf = MODULE / "config" / "rclone_images.conf"
    if not conf.is_file(): log.error("No existe %s", conf); return False
    result = subprocess.run([binary, "--config", str(conf), "copyto", str(local), f"grafana_images_r2:{c.bucket}/{key}"], capture_output=True, text=True, timeout=90, check=False)
    if result.returncode: log.error("R2 rechazo %s: %s", key, result.stderr.strip()[:300]); return False
    return True

def delete_remote(c: Config, key: str, dry: bool, log: logging.Logger) -> bool:
    if dry: log.info("Seco: se retiraria %s", key); return True
    binary = shutil.which("rclone")
    conf = MODULE / "config" / "rclone_images.conf"
    if not binary or not conf.is_file(): return False
    result = subprocess.run([binary, "--config", str(conf), "deletefile", f"grafana_images_r2:{c.bucket}/{key}"], capture_output=True, text=True, timeout=90, check=False)
    if result.returncode:
        log.warning("No se pudo retirar imagen historica %s: %s", key, result.stderr.strip()[:240]); return False
    return True

def choose_history(all_images: list[tuple[datetime, Path]], latest: datetime, c: Config) -> list[tuple[datetime, datetime, Path]]:
    """Choose captures for clock-aligned slots (:00 and :30 by default)."""
    count = (c.hours * 60) // c.slot_minutes
    end = latest.replace(minute=(latest.minute // c.slot_minutes) * c.slot_minutes, second=0, microsecond=0)
    start = end - timedelta(minutes=c.slot_minutes * (count - 1)); slots = []
    for index in range(count):
        target = start + timedelta(minutes=index * c.slot_minutes)
        candidates = [(abs((stamp - target).total_seconds()), stamp, path) for stamp, path in all_images if abs((stamp - target).total_seconds()) <= c.slot_minutes * 60]
        if candidates:
            _, stamp, path = min(candidates); slots.append((stamp, path))
            slots[-1] = (target, stamp, path)
    return slots

def cycle(c: Config, dry: bool, log: logging.Logger) -> int:
    now = datetime.now(c.timezone); found = images(c.observations_root, now, c.timezone)
    if not found: log.info("Aun no hay imagenes recientes disponibles"); return 0
    latest_stamp, latest = found[-1]; state = load_state(); objects = state.setdefault("objects", {}); out = MODULE / "state" / "images" / "prepared"; changed = 0
    selected = [(latest_stamp, latest_stamp, latest, "latest.jpg"), *[(slot, captured, path, f"history/{slot:%Y%m%d_%H%M}.jpg") for slot, captured, path in choose_history(found, latest_stamp, c)]]
    history_keys = {key for _, _, _, key in selected[1:]}
    for old_key in [key for key in objects if key.startswith("history/") and key not in history_keys]:
        if delete_remote(c, old_key, dry, log):
            objects.pop(old_key, None)
    manifest = {"updated_at": latest_stamp.isoformat(), "current": {"url": "latest.jpg", "timestamp": latest_stamp.isoformat()}, "items": [{"url": key, "timestamp": slot.isoformat(), "captured_at": captured.isoformat()} for slot, captured, _, key in selected[1:]]}
    for _, captured, source, key in selected:
        signature = f"{source}:{source.stat().st_mtime_ns}:{source.stat().st_size}"
        if objects.get(key) == signature: continue
        local = out / key
        if make_jpeg(source, local, c.width, c.quality) and rclone(c, local, key, dry, log): objects[key] = signature; changed += 1
    manifest_text = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    manifest_file = out / "history.json"; manifest_file.parent.mkdir(parents=True, exist_ok=True); manifest_file.write_text(manifest_text, encoding="utf-8")
    if objects.get("history.json") != manifest_text and rclone(c, manifest_file, "history.json", dry, log):
        objects["history.json"] = manifest_text; changed += 1
    if not dry: save_state(state)
    log.info("Ciclo imagenes: encontradas=%s, publicadas=%s, actual=%s", len(found), changed, latest.name); return 0

def main() -> int:
    parser = argparse.ArgumentParser(); parser.add_argument("--config", required=True); parser.add_argument("--check-config", action="store_true"); parser.add_argument("--status", action="store_true"); parser.add_argument("--once", action="store_true"); parser.add_argument("--dry-run", action="store_true"); args = parser.parse_args()
    c, errors = config(Path(args.config))
    if errors:
        for error in errors: print(f"ERROR: {error}", file=sys.stderr)
        return 2
    assert c
    if args.check_config: print(f"Configuracion de imagenes valida. Bucket: {c.bucket}; URL publica: {c.public}"); return 0
    if args.status: print(f"Imagenes habilitadas: si\nEstado: {state_path()}\nLog: {c.log}\nURL publica: {c.public}"); return 0
    log = logger(c)
    if args.once: return cycle(c, args.dry_run, log)
    log.info("Publicador de imagenes iniciado; intervalo=%ss", c.interval)
    while True:
        try: cycle(c, False, log)
        except Exception: log.exception("Error auxiliar al publicar imagenes; se reintentara")
        time.sleep(c.interval)
if __name__ == "__main__": raise SystemExit(main())
