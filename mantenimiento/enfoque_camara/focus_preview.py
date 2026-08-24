#!/usr/bin/env python3
"""Vista web independiente para enfocar manualmente la camara all-sky.

La utilidad no importa ni ejecuta el flujo de adquisicion. Solo comparte con
el observatorio el flock de ``runtime/locks/camera.lock`` y mantiene las
capturas MJPEG en memoria.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit


FOCUS_PREVIEW_INTERVAL_SEC = 2.0
DEFAULT_SERVICE_NAME = "estacion-allsky.service"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8000
DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 960
DEFAULT_SENSOR_MODE = ""
DEFAULT_SHUTTER_US = 500_000
DEFAULT_GAIN = 4.0
FIRST_FRAME_TIMEOUT_SEC = 15.0

SOI = b"\xff\xd8"
EOI = b"\xff\xd9"


class FocusPreviewError(RuntimeError):
    """Error esperado que debe mostrarse sin traceback."""


class CameraBusyError(FocusPreviewError):
    """El bloqueo cooperativo de la camara ya tiene propietario."""


class CameraControlLock:
    """Mantiene el mismo flock que usa estacion_allsky.camera."""

    def __init__(self, lock_path: Path, service_name: str):
        self.lock_path = lock_path
        self.service_name = service_name
        self._file = None
        self._fcntl = None

    def __enter__(self):
        try:
            import fcntl
        except ImportError as error:
            raise FocusPreviewError(
                "Esta herramienta necesita Linux/fcntl para bloquear la camara con seguridad."
            ) from error

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.lock_path.open("a+", encoding="utf-8")
        self._fcntl = fcntl
        try:
            fcntl.flock(
                self._file.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )
        except BlockingIOError as error:
            self._file.close()
            self._file = None
            raise CameraBusyError(
                "La camara esta siendo usada por otro proceso. "
                f"Deten {self.service_name} si es quien la controla."
            ) from error
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        if self._file is not None:
            try:
                self._fcntl.flock(self._file.fileno(), self._fcntl.LOCK_UN)
            finally:
                self._file.close()
                self._file = None


def service_is_active(service_name: str) -> Optional[bool]:
    """Devuelve True/False, o None si systemd no esta disponible."""
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "--quiet", service_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return result.returncode == 0


def require_service_stopped(service_name: str) -> None:
    if service_is_active(service_name):
        raise FocusPreviewError(
            f"El servicio normal {service_name!r} esta activo.\n"
            "No se ha intentado abrir la camara. Detenlo primero con:\n\n"
            f"  sudo systemctl stop {service_name}\n\n"
            "Cuando termines el enfoque, puedes iniciarlo de nuevo con:\n\n"
            f"  sudo systemctl start {service_name}"
        )


def build_rpicam_command(args: argparse.Namespace) -> list[str]:
    fps = 1.0 / args.interval
    command = [
        args.rpicam_vid,
        "--nopreview",
        "--timeout", "0",
        "--codec", "mjpeg",
        "--framerate", f"{fps:g}",
        "--width", str(args.width),
        "--height", str(args.height),
        "--shutter", str(args.shutter_us),
        "--gain", f"{args.gain:g}",
        "--quality", str(args.jpeg_quality),
        "--awb", "auto",
        "--flush",
        "--output", "-",
    ]
    if args.sensor_mode:
        command[command.index("--output"):command.index("--output")] = [
            "--mode", args.sensor_mode
        ]
    return command


class MjpegFrameSource:
    """Ejecuta rpicam-vid y conserva exclusivamente el ultimo JPEG completo."""

    def __init__(self, command: list[str]):
        self.command = command
        self._process: Optional[subprocess.Popen] = None
        self._reader: Optional[threading.Thread] = None
        self._stderr_reader: Optional[threading.Thread] = None
        self._frame_condition = threading.Condition()
        self._latest_frame: Optional[bytes] = None
        self._sequence = 0
        self._last_frame_monotonic: Optional[float] = None
        self._stderr_lines = deque(maxlen=12)
        self._stopping = False

    def start(self) -> None:
        try:
            self._process = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=True,
            )
        except FileNotFoundError as error:
            raise FocusPreviewError(
                f"No se encontro {self.command[0]!r}. Instala rpicam-apps "
                "o indica el binario con --rpicam-vid."
            ) from error

        self._reader = threading.Thread(
            target=self._read_frames,
            name="focus-camera-frames",
            daemon=True,
        )
        self._stderr_reader = threading.Thread(
            target=self._read_stderr,
            name="focus-camera-stderr",
            daemon=True,
        )
        self._reader.start()
        self._stderr_reader.start()
        self._wait_for_first_frame()

    def _wait_for_first_frame(self) -> None:
        deadline = time.monotonic() + FIRST_FRAME_TIMEOUT_SEC
        with self._frame_condition:
            while self._latest_frame is None:
                process = self._process
                if process is not None and process.poll() is not None:
                    diagnostic = self.diagnostic()
                    self.stop()
                    raise FocusPreviewError(
                        "No se pudo abrir la camara con rpicam-vid. "
                        "Comprueba que ningun proceso externo la este usando."
                        + (f"\nDetalle: {diagnostic}" if diagnostic else "")
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.stop()
                    raise FocusPreviewError(
                        "La camara no entrego ninguna imagen en "
                        f"{FIRST_FRAME_TIMEOUT_SEC:g} s."
                    )
                self._frame_condition.wait(timeout=min(remaining, 0.2))

    def _read_frames(self) -> None:
        buffer = bytearray()
        stream = self._process.stdout
        try:
            while not self._stopping:
                chunk = stream.read(65536)
                if not chunk:
                    break
                buffer.extend(chunk)
                while True:
                    start = buffer.find(SOI)
                    if start < 0:
                        if len(buffer) > 1:
                            del buffer[:-1]
                        break
                    if start:
                        del buffer[:start]
                    end = buffer.find(EOI, 2)
                    if end < 0:
                        break
                    frame = bytes(buffer[:end + 2])
                    del buffer[:end + 2]
                    with self._frame_condition:
                        self._latest_frame = frame
                        self._sequence += 1
                        self._last_frame_monotonic = time.monotonic()
                        self._frame_condition.notify_all()
        finally:
            with self._frame_condition:
                self._frame_condition.notify_all()

    def _read_stderr(self) -> None:
        stream = self._process.stderr
        for raw_line in iter(stream.readline, b""):
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line:
                self._stderr_lines.append(line)

    def latest(self) -> tuple[Optional[bytes], int, Optional[float]]:
        with self._frame_condition:
            age = None
            if self._last_frame_monotonic is not None:
                age = max(0.0, time.monotonic() - self._last_frame_monotonic)
            return self._latest_frame, self._sequence, age

    def diagnostic(self) -> str:
        return " | ".join(self._stderr_lines)

    def status(self, stale_after_sec: float = 5.0) -> dict:
        _frame, sequence, age = self.latest()
        process = self._process
        running = process is not None and process.poll() is None
        fresh = age is not None and age <= stale_after_sec
        if not running:
            error = self.diagnostic()
        elif sequence == 0:
            error = "La camara todavia no ha entregado imagenes."
        elif not fresh:
            error = f"La imagen de la camara lleva {age:.1f} s sin actualizarse."
        else:
            error = ""
        return {
            "ok": running and sequence > 0 and fresh,
            "running": running,
            "sequence": sequence,
            "frame_age_sec": None if age is None else round(age, 3),
            "error": error,
        }

    def stop(self) -> None:
        self._stopping = True
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        self._process = None

    def __enter__(self):
        try:
            self.start()
        except BaseException:
            self.stop()
            raise
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        self.stop()


INDEX_HTML = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Enfoque de cámara all-sky</title>
<style>
:root { color-scheme: dark; --accent:#ffd43b; --danger:#ff5d5d; --panel:#171a20; }
* { box-sizing:border-box; }
body { margin:0; padding:clamp(10px,2vw,24px); background:#090a0d; color:#f4f5f7;
       font-family:system-ui,-apple-system,"Segoe UI",sans-serif; }
header { display:flex; align-items:center; justify-content:space-between; gap:12px;
         margin-bottom:12px; flex-wrap:wrap; }
h1 { font-size:clamp(1.15rem,3vw,1.65rem); margin:0; }
.status { display:flex; align-items:center; gap:8px; color:#bec4ce; font-variant-numeric:tabular-nums; }
.dot { width:11px; height:11px; border-radius:50%; background:#777; }
.dot.ok { background:#42d17b; box-shadow:0 0 10px #42d17b; }
.dot.error { background:var(--danger); box-shadow:0 0 10px var(--danger); }
.toolbar { display:flex; align-items:center; gap:8px; margin-bottom:12px; flex-wrap:wrap; }
.toolbar span { color:#bec4ce; }
button { min-height:42px; padding:7px 14px; border:1px solid #49515e; border-radius:8px;
         color:#fff; background:#252b34; font-weight:650; cursor:pointer; }
button.active { border-color:var(--accent); color:#111; background:var(--accent); }
.views { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:14px; }
figure { margin:0; padding:10px; background:var(--panel); border:1px solid #303640; border-radius:10px; }
figcaption { margin:0 0 8px; font-weight:700; }
.canvas-wrap { position:relative; width:100%; background:#000; line-height:0; overflow:hidden; border-radius:5px; }
canvas { display:block; width:100%; height:auto; touch-action:none; user-select:none; }
#overview { cursor:crosshair; }
.hint { margin:9px 0 0; color:#adb4bf; font-size:.9rem; line-height:1.35; }
#error { display:none; margin-bottom:12px; padding:10px 12px; border-radius:8px;
         color:#fff; background:#742b32; white-space:pre-wrap; }
@media (max-width:800px) { .views { grid-template-columns:1fr; } }
</style>
</head>
<body>
<header>
  <h1>Enfoque de cámara all-sky</h1>
  <div class="status"><span id="dot" class="dot"></span><span id="status">Conectando…</span></div>
</header>
<div id="error"></div>
<div class="toolbar">
  <span>Ampliación:</span>
  <button data-zoom="4">4×</button>
  <button data-zoom="6" class="active">6×</button>
  <button data-zoom="10">10×</button>
</div>
<main class="views">
  <figure>
    <figcaption>Vista general — toca para elegir la zona</figcaption>
    <div class="canvas-wrap"><canvas id="overview"></canvas></div>
    <p class="hint">El recuadro amarillo indica exactamente la región ampliada.</p>
  </figure>
  <figure>
    <figcaption>Zona ampliada</figcaption>
    <div class="canvas-wrap"><canvas id="zoom"></canvas></div>
    <p class="hint">La interpolación está desactivada para que los cambios finos de nitidez sean visibles.</p>
  </figure>
</main>
<script>
const intervalMs = __INTERVAL_MS__;
const overview = document.getElementById('overview');
const zoom = document.getElementById('zoom');
const overviewCtx = overview.getContext('2d');
const zoomCtx = zoom.getContext('2d');
const statusText = document.getElementById('status');
const statusDot = document.getElementById('dot');
const errorBox = document.getElementById('error');
let center = {x:0.5, y:0.5};
let zoomFactor = 6;
let lastImage = null;
let timer = null;
let requestNumber = 0;

function cropFor(image) {
  const aspect = zoom.width / zoom.height;
  let w = image.width / zoomFactor;
  let h = w / aspect;
  if (h > image.height) { h = image.height / zoomFactor; w = h * aspect; }
  let x = center.x * image.width - w / 2;
  let y = center.y * image.height - h / 2;
  x = Math.max(0, Math.min(image.width - w, x));
  y = Math.max(0, Math.min(image.height - h, y));
  return {x,y,w,h};
}

function render(image) {
  if (overview.width !== image.width || overview.height !== image.height) {
    overview.width = image.width; overview.height = image.height;
    zoom.width = 960; zoom.height = Math.round(960 * image.height / image.width);
  }
  overviewCtx.drawImage(image, 0, 0);
  const crop = cropFor(image);
  overviewCtx.save();
  overviewCtx.strokeStyle = '#ffd43b';
  overviewCtx.lineWidth = Math.max(4, image.width / 450);
  overviewCtx.shadowColor = '#000'; overviewCtx.shadowBlur = 5;
  overviewCtx.strokeRect(crop.x, crop.y, crop.w, crop.h);
  overviewCtx.beginPath();
  overviewCtx.moveTo(crop.x + crop.w/2 - 14, crop.y + crop.h/2);
  overviewCtx.lineTo(crop.x + crop.w/2 + 14, crop.y + crop.h/2);
  overviewCtx.moveTo(crop.x + crop.w/2, crop.y + crop.h/2 - 14);
  overviewCtx.lineTo(crop.x + crop.w/2, crop.y + crop.h/2 + 14);
  overviewCtx.stroke(); overviewCtx.restore();
  zoomCtx.imageSmoothingEnabled = false;
  zoomCtx.drawImage(image, crop.x, crop.y, crop.w, crop.h, 0, 0, zoom.width, zoom.height);
}

function choosePoint(event) {
  if (!lastImage) return;
  event.preventDefault();
  const rect = overview.getBoundingClientRect();
  center.x = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  center.y = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
  render(lastImage);
}
overview.addEventListener('pointerdown', choosePoint);

document.querySelectorAll('[data-zoom]').forEach(button => {
  button.addEventListener('click', () => {
    zoomFactor = Number(button.dataset.zoom);
    document.querySelectorAll('[data-zoom]').forEach(b => b.classList.toggle('active', b === button));
    if (lastImage) render(lastImage);
  });
});

async function refreshStatus() {
  try {
    const response = await fetch('/status', {cache:'no-store'});
    const data = await response.json();
    if (!data.ok) throw new Error(data.error || 'La cámara dejó de responder');
  } catch (error) {
    statusDot.className = 'dot error';
    statusText.textContent = 'Error de cámara';
    errorBox.style.display = 'block';
    errorBox.textContent = error.message;
  }
}

function scheduleNext() {
  clearTimeout(timer);
  timer = setTimeout(loadFrame, intervalMs);
}

function loadFrame() {
  const image = new Image();
  image.onload = () => {
    lastImage = image; render(image);
    statusDot.className = 'dot ok';
    statusText.textContent = 'Actualizando cada ' + (intervalMs/1000).toFixed(1) + ' s';
    errorBox.style.display = 'none';
    scheduleNext();
  };
  image.onerror = () => { refreshStatus().finally(scheduleNext); };
  image.src = '/frame.jpg?n=' + (++requestNumber) + '&t=' + Date.now();
}
loadFrame();
</script>
</body>
</html>
"""


class FocusHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, frame_source: MjpegFrameSource, interval: float):
        super().__init__(address, FocusRequestHandler)
        self.frame_source = frame_source
        self.frame_stale_after_sec = max(3.0, interval * 4)
        self.index_html = INDEX_HTML.replace(
            "__INTERVAL_MS__", str(max(100, round(interval * 1000)))
        ).encode("utf-8")


class FocusRequestHandler(BaseHTTPRequestHandler):
    server_version = "FocusPreview/1.0"

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/":
            self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", self.server.index_html)
        elif path == "/frame.jpg":
            frame, _sequence, _age = self.server.frame_source.latest()
            status = self.server.frame_source.status(self.server.frame_stale_after_sec)
            if frame is None or not status["ok"]:
                message = (status["error"] or "Camara iniciando").encode("utf-8")
                self._send_bytes(HTTPStatus.SERVICE_UNAVAILABLE, "text/plain; charset=utf-8", message)
            else:
                self._send_bytes(HTTPStatus.OK, "image/jpeg", frame)
        elif path == "/status":
            payload = json.dumps(
                self.server.frame_source.status(self.server.frame_stale_after_sec)
            ).encode("utf-8")
            self._send_bytes(HTTPStatus.OK, "application/json; charset=utf-8", payload)
        elif path == "/favicon.ico":
            self._send_bytes(HTTPStatus.NO_CONTENT, "image/x-icon", b"")
        else:
            self._send_bytes(HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"No encontrado")

    def _send_bytes(self, status: HTTPStatus, content_type: str, payload: bytes):
        self.send_response(status.value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def log_message(self, _format, *_args):
        return


def project_root_default() -> Path:
    configured = os.environ.get("ESTACION_ALLSKY_PROJECT_ROOT")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Vista web temporal para el enfoque manual de la camara all-sky."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="Direccion de escucha (por defecto: %(default)s).")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Puerto web (por defecto: %(default)s).")
    parser.add_argument("--interval", type=float, default=FOCUS_PREVIEW_INTERVAL_SEC, help="Intervalo entre imagenes en segundos (por defecto: %(default)s).")
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    parser.add_argument("--shutter-us", type=int, default=DEFAULT_SHUTTER_US, help="Tiempo de exposicion fijo en microsegundos (por defecto: %(default)s).")
    parser.add_argument("--gain", type=float, default=DEFAULT_GAIN, help="Ganancia analogica fija (por defecto: %(default)g).")
    parser.add_argument("--sensor-mode", default=DEFAULT_SENSOR_MODE, help="Modo de sensor de rpicam; cadena vacia para seleccion automatica.")
    parser.add_argument("--jpeg-quality", type=int, default=90)
    parser.add_argument("--rpicam-vid", default=os.environ.get("ESTACION_ALLSKY_RPICAM_VID_COMMAND", "rpicam-vid"))
    parser.add_argument("--service-name", default=DEFAULT_SERVICE_NAME, help="Servicio normal que debe estar detenido.")
    parser.add_argument("--project-root", type=Path, default=project_root_default(), help="Raiz de Estacion_AllSky, usada solo para localizar runtime/locks/camera.lock.")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval debe ser mayor que cero")
    if args.width <= 0 or args.height <= 0:
        parser.error("--width y --height deben ser mayores que cero")
    if args.shutter_us <= 0:
        parser.error("--shutter-us debe ser mayor que cero")
    if args.gain <= 0:
        parser.error("--gain debe ser mayor que cero")
    frame_period_us = args.interval * 1_000_000
    if args.shutter_us > frame_period_us:
        parser.error(
            "--shutter-us no puede superar el intervalo entre imagenes "
            f"({frame_period_us:.0f} microsegundos)"
        )
    if not 1 <= args.jpeg_quality <= 100:
        parser.error("--jpeg-quality debe estar entre 1 y 100")
    if not 1 <= args.port <= 65535:
        parser.error("--port debe estar entre 1 y 65535")
    args.project_root = args.project_root.expanduser().resolve()
    return args


def local_urls(host: str, port: int) -> list[str]:
    if host not in {"0.0.0.0", "::"}:
        return [f"http://{host}:{port}"]
    addresses = set()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = item[4][0]
            if not address.startswith("127."):
                addresses.add(address)
    except socket.gaierror:
        pass
    if not addresses:
        return [f"http://<IP-DE-LA-RASPBERRY>:{port}"]
    return [f"http://{address}:{port}" for address in sorted(addresses)]


def run(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    lock_path = args.project_root / "runtime" / "locks" / "camera.lock"

    require_service_stopped(args.service_name)
    with CameraControlLock(lock_path, args.service_name):
        # Cierra la carrera entre la primera consulta y la adquisicion del lock.
        require_service_stopped(args.service_name)
        command = build_rpicam_command(args)
        with MjpegFrameSource(command) as frame_source:
            server = FocusHTTPServer((args.host, args.port), frame_source, args.interval)
            print("Camara reservada exclusivamente para el enfoque.")
            print("Abre desde un equipo de la misma red:")
            for url in local_urls(args.host, args.port):
                print(f"  {url}")
            print("Pulsa Ctrl+C para cerrar y liberar la camara.")
            try:
                server.serve_forever(poll_interval=0.25)
            except KeyboardInterrupt:
                print("\nCerrando la vista de enfoque...")
            finally:
                server.server_close()
    print("Camara liberada correctamente.")
    return 0


def main() -> int:
    def stop_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_on_signal)
    try:
        return run()
    except KeyboardInterrupt:
        print("\nCierre solicitado; la camara ha sido liberada.")
        return 130
    except FocusPreviewError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
