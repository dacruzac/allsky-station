"""Registro y bloqueos independientes de cada rama auxiliar."""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from app import config


def get_logger(name: str, filename: str) -> logging.Logger:
    config.ensure_runtime_directories()
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, config.LOG_LEVEL, logging.INFO))
    logger.propagate = False
    target = (config.LOG_ROOT / filename).resolve()
    matching = False
    for handler in list(logger.handlers):
        if not isinstance(handler, logging.FileHandler):
            continue
        if Path(handler.baseFilename).resolve() == target:
            matching = True
            continue
        # A changed configuration (or a new night-specific test directory)
        # must not retain an open Windows file handle or keep logging elsewhere.
        logger.removeHandler(handler)
        handler.close()
    if not matching:
        handler = logging.FileHandler(target, encoding="utf-8")
        handler.setFormatter(logging.Formatter(config.LOG_FORMAT))
        logger.addHandler(handler)
    return logger


def _pid_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _lock_file_is_stale(path: Path, stale_hours: float) -> bool:
    """Return whether a lock file has exceeded its allowed age."""
    try:
        return time.time() - path.stat().st_mtime > stale_hours * 3600
    except FileNotFoundError:
        return False


@contextmanager
def exclusive_lock(name: str, logger: logging.Logger, stale_hours: float = 12) -> Iterator[bool]:
    """Acquire a named cooperative lock; yields False when another task owns it."""
    config.ensure_runtime_directories()
    path = config.LOCK_ROOT / name
    payload = {"pid": os.getpid(), "created_at": datetime.now().isoformat(), "lock": name}
    fd: int | None = None
    for attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                previous = json.loads(path.read_text(encoding="utf-8"))
                created = datetime.fromisoformat(previous.get("created_at", ""))
                stale = time.time() - created.timestamp() > stale_hours * 3600
                if stale and not _pid_alive(previous.get("pid")) and attempt == 0:
                    path.unlink(missing_ok=True)
                    logger.warning("Lock huérfano eliminado: %s", path)
                    continue
            except Exception:
                if attempt == 0 and _lock_file_is_stale(path, stale_hours):
                    path.unlink(missing_ok=True)
                    logger.warning("Lock corrupto y vencido eliminado: %s", path)
                    continue
                logger.warning("Lock no interpretable o activo; se omite la tarea: %s", path)
            else:
                logger.info("Tarea ya en ejecución; se omite: %s", name)
            yield False
            return
    if fd is None:
        logger.info("No se pudo adquirir lock: %s", name)
        yield False
        return
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        logger.info("Lock adquirido: %s", path)
        yield True
    finally:
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
            if current.get("pid") == os.getpid():
                path.unlink(missing_ok=True)
                logger.info("Lock liberado: %s", path)
        except FileNotFoundError:
            pass
        except Exception:
            logger.exception("No se pudo liberar lock: %s", path)
