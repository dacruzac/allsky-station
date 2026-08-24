#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WITH_BME280=false
WITH_TSL2591=false
WITH_WIND=false
WITH_CALIBRATION=false
WITH_DEV=false

usage() {
  printf '%s\n' "Uso: ./install.sh [--with-bme280] [--with-tsl2591] [--with-wind] [--with-calibration] [--dev]"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-bme280) WITH_BME280=true ;;
    --with-tsl2591) WITH_TSL2591=true ;;
    --with-wind) WITH_WIND=true ;;
    --with-calibration) WITH_CALIBRATION=true ;;
    --dev) WITH_DEV=true ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'Opción desconocida: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

python3 -m venv --system-site-packages "$PROJECT_ROOT/.venv"
"$PROJECT_ROOT/.venv/bin/python" -m pip install --upgrade pip
"$PROJECT_ROOT/.venv/bin/python" -m pip install -r "$PROJECT_ROOT/requirements.txt"
$WITH_BME280 && "$PROJECT_ROOT/.venv/bin/python" -m pip install -r "$PROJECT_ROOT/app/requirements-sensor-bme280.txt"
$WITH_TSL2591 && "$PROJECT_ROOT/.venv/bin/python" -m pip install -r "$PROJECT_ROOT/app/requirements-sensor-tsl2591.txt"
$WITH_WIND && "$PROJECT_ROOT/.venv/bin/python" -m pip install -r "$PROJECT_ROOT/app/requirements-sensor-wind.txt"
$WITH_CALIBRATION && "$PROJECT_ROOT/.venv/bin/python" -m pip install -r "$PROJECT_ROOT/tools/calibration/geometria/requirements.txt"
$WITH_DEV && "$PROJECT_ROOT/.venv/bin/python" -m pip install -r "$PROJECT_ROOT/requirements-dev.txt"

mkdir -p "$PROJECT_ROOT/runtime/logs" "$PROJECT_ROOT/runtime/locks" \
  "$PROJECT_ROOT/runtime/estado" "$PROJECT_ROOT/calibracion/activa/geometria"
if [[ ! -f "$PROJECT_ROOT/configuracion/estacion-allsky.env" ]]; then
  cp "$PROJECT_ROOT/configuracion/estacion-allsky.env.example" \
    "$PROJECT_ROOT/configuracion/estacion-allsky.env"
  chmod 600 "$PROJECT_ROOT/configuracion/estacion-allsky.env"
  printf '%s\n' "Creado configuracion/estacion-allsky.env: edítelo antes de iniciar la estación."
else
  printf '%s\n' "Se conserva la configuración local existente."
fi

printf '%s\n' "Dependencias Python preparadas. No se han instalado servicios ni tareas cron."
printf '%s\n' "Continúe en docs/configuration.md y docs/first-capture.md."
