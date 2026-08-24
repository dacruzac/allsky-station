#!/usr/bin/env python3
"""Actualiza el dashboard All-Sky existente sin editar paneles a mano.

El token se solicita de forma oculta y no se guarda. El script conserva los
paneles no relacionados (por ejemplo, la imagen actual) y solo normaliza los
paneles de brillo, cobertura nubosa y viento solicitados.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from copy import deepcopy
from pathlib import Path


DASHBOARD_TITLE = "Observatorio All-Sky"
BRIGHTNESS_GLOBAL = (
    'allsky_brightness_hourly_global_lunar_excluded_instrumental'
    '{station="$station"}'
)
BRIGHTNESS_ZENITH = (
    'allsky_brightness_hourly_zenith_lunar_excluded_instrumental'
    '{station="$station"}'
)
WIND_SPEED = 'allsky_observation_wind_speed_knots{station="$station"}'
WIND_GUST = 'allsky_observation_wind_gust_knots{station="$station"}'


class GrafanaError(RuntimeError):
    """Error seguro de la API que nunca incluye el token."""


def _normalise(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join(
        "".join(char for char in text if not unicodedata.combining(char))
        .casefold()
        .split()
    )


def _expressions(panel: dict) -> list[str]:
    return [
        str(target.get("expr", ""))
        for target in panel.get("targets", [])
        if isinstance(target, dict)
    ]


def _is_brightness(panel: dict) -> bool:
    title = _normalise(panel.get("title"))
    expressions = _expressions(panel)
    return (
        "brillo instrumental relativo" in title
        or any("allsky_brightness_hourly_" in expr for expr in expressions)
    )


def _is_wind(panel: dict) -> bool:
    title = _normalise(panel.get("title"))
    expressions = _expressions(panel)
    return (
        "viento" in title
        or any("wind_speed_knots" in expr or "wind_gust_knots" in expr for expr in expressions)
    )


def _datasource(panel: dict | None, panels: list[dict]) -> dict:
    if panel and isinstance(panel.get("datasource"), dict):
        return deepcopy(panel["datasource"])
    for candidate in panels:
        if isinstance(candidate.get("datasource"), dict):
            return deepcopy(candidate["datasource"])
    return {"type": "prometheus", "uid": "${datasource}"}


def _timeseries_custom(*, span_nulls: bool | int) -> dict:
    return {
        "axisBorderShow": False,
        "axisCenteredZero": False,
        "axisColorMode": "text",
        "axisLabel": "",
        "axisPlacement": "auto",
        "barAlignment": 0,
        "drawStyle": "line",
        "fillOpacity": 10,
        "gradientMode": "none",
        "hideFrom": {"legend": False, "tooltip": False, "viz": False},
        "insertNulls": False,
        "lineInterpolation": "linear",
        "lineWidth": 2,
        "pointSize": 5,
        "scaleDistribution": {"type": "linear"},
        "showPoints": "never",
        "spanNulls": span_nulls,
        "stacking": {"group": "A", "mode": "none"},
        "thresholdsStyle": {"mode": "off"},
    }


def _brightness_panel(panel: dict, panels: list[dict]) -> dict:
    updated = deepcopy(panel)
    updated.update(
        {
            "datasource": _datasource(panel, panels),
            "description": (
                "Medianas horarias global y cenital (altura mayor de 60 grados) "
                "del brillo instrumental relativo, con la Luna excluida. Se conectan "
                "solo muestras horarias consecutivas; el tramo diurno queda vacío."
            ),
            "fieldConfig": {
                "defaults": {
                    "color": {"mode": "palette-classic"},
                    "custom": _timeseries_custom(span_nulls=5_400_000),
                    "unit": "short",
                },
                "overrides": [],
            },
            "options": {
                "legend": {
                    "calcs": ["lastNotNull", "min", "max"],
                    "displayMode": "table",
                    "placement": "bottom",
                    "showLegend": True,
                },
                "tooltip": {"mode": "multi", "sort": "none"},
            },
            "targets": [
                {
                    "expr": BRIGHTNESS_GLOBAL,
                    "legendFormat": "Global (Luna excluida)",
                    "refId": "A",
                },
                {
                    "expr": BRIGHTNESS_ZENITH,
                    "legendFormat": "Cénit >60° (Luna excluida)",
                    "refId": "B",
                },
            ],
            "title": "Brillo instrumental relativo",
            "type": "timeseries",
        }
    )
    updated.pop("transformations", None)
    return updated


def _wind_panel(panel: dict, panels: list[dict]) -> dict:
    updated = deepcopy(panel)
    updated.update(
        {
            "datasource": _datasource(panel, panels),
            "description": (
                "La velocidad es la media entre registros consecutivos. La racha es "
                "el máximo de la media móvil de 3 s dentro del intervalo."
            ),
            "fieldConfig": {
                "defaults": {
                    "color": {"mode": "palette-classic"},
                    "custom": _timeseries_custom(span_nulls=False),
                    "decimals": 1,
                    "unit": "velocityknot",
                },
                "overrides": [],
            },
            "options": {
                "legend": {
                    "calcs": ["lastNotNull", "mean", "max"],
                    "displayMode": "table",
                    "placement": "bottom",
                    "showLegend": True,
                },
                "tooltip": {"mode": "multi", "sort": "desc"},
            },
            "targets": [
                {"expr": WIND_SPEED, "legendFormat": "Velocidad media", "refId": "A"},
                {"expr": WIND_GUST, "legendFormat": "Racha máxima (3 s)", "refId": "B"},
            ],
            "title": "Viento y rachas",
            "type": "timeseries",
        }
    )
    updated.pop("transformations", None)
    return updated


def patch_dashboard(dashboard: dict) -> tuple[dict, dict[str, int]]:
    """Devuelve una copia corregida y un resumen de los cambios."""
    updated = deepcopy(dashboard)
    panels = updated.get("panels")
    if not isinstance(panels, list):
        raise GrafanaError("El dashboard no contiene una lista de paneles válida")
    panels = [panel for panel in panels if isinstance(panel, dict)]

    brightness_indexes = [index for index, panel in enumerate(panels) if _is_brightness(panel)]
    if brightness_indexes:
        keep_brightness = min(
            brightness_indexes,
            key=lambda index: (
                panels[index].get("gridPos", {}).get("y", 10**9),
                panels[index].get("gridPos", {}).get("x", 10**9),
            ),
        )
        panels[keep_brightness] = _brightness_panel(panels[keep_brightness], panels)
    else:
        keep_brightness = len(panels)
        panels.append(
            _brightness_panel(
                {
                    "id": max((int(panel.get("id", 0)) for panel in panels), default=0) + 1,
                    "gridPos": {"h": 8, "w": 12, "x": 0, "y": 10**6},
                },
                panels,
            )
        )

    removed_brightness = 0
    deduplicated: list[dict] = []
    brightness_panel = panels[keep_brightness]
    for panel in panels:
        if panel is not brightness_panel and _is_brightness(panel):
            removed_brightness += 1
            continue
        deduplicated.append(panel)
    panels = deduplicated

    cloud_renamed = 0
    for panel in panels:
        if _normalise(panel.get("title")).startswith("cobertura nubosa"):
            if panel.get("title") != "Cobertura nubosa":
                cloud_renamed += 1
            panel["title"] = "Cobertura nubosa"

    wind_indexes = [index for index, panel in enumerate(panels) if _is_wind(panel)]
    new_indexes = [
        index for index, panel in enumerate(panels)
        if _normalise(panel.get("title")) == "new panel"
    ]
    if wind_indexes:
        keep_wind = wind_indexes[0]
    elif new_indexes:
        keep_wind = new_indexes[0]
    else:
        keep_wind = len(panels)
        next_id = max((int(panel.get("id", 0)) for panel in panels), default=0) + 1
        bottom = max(
            (
                int(panel.get("gridPos", {}).get("y", 0))
                + int(panel.get("gridPos", {}).get("h", 0))
                for panel in panels
            ),
            default=0,
        )
        panels.append({"id": next_id, "gridPos": {"h": 8, "w": 24, "x": 0, "y": bottom}})
    panels[keep_wind] = _wind_panel(panels[keep_wind], panels)

    wind_panel = panels[keep_wind]
    cleaned: list[dict] = []
    removed_errors = 0
    removed_wind = 0
    for panel in panels:
        if panel is wind_panel:
            cleaned.append(panel)
        elif _is_wind(panel):
            removed_wind += 1
        elif _normalise(panel.get("title")) == "new panel":
            removed_errors += 1
        else:
            cleaned.append(panel)

    # Si se tuvo que añadir el brillo al final, colóquelo debajo del contenido real.
    for panel in cleaned:
        if panel is brightness_panel and panel.get("gridPos", {}).get("y") == 10**6:
            bottom = max(
                (
                    int(item.get("gridPos", {}).get("y", 0))
                    + int(item.get("gridPos", {}).get("h", 0))
                    for item in cleaned
                    if item is not panel
                ),
                default=0,
            )
            panel["gridPos"] = {"h": 8, "w": 12, "x": 0, "y": bottom}

    updated["panels"] = cleaned
    updated["version"] = int(updated.get("version", 0))
    return updated, {
        "brightness_duplicates_removed": removed_brightness,
        "cloud_titles_renamed": cloud_renamed,
        "error_panels_removed": removed_errors,
        "wind_duplicates_removed": removed_wind,
    }


class GrafanaClient:
    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url.rstrip("/")
        if not self.base_url.startswith("https://"):
            raise GrafanaError("La URL de Grafana debe comenzar por https://")
        self.token = token

    def request(self, path: str, *, method: str = "GET", body: dict | None = None):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "Observatorio-AllSky-Dashboard-Updater/1.0",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise GrafanaError(f"Grafana respondió HTTP {exc.code} al acceder a {path}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise GrafanaError(f"No se pudo acceder a la API de Grafana en {self.base_url}") from exc

    def find_uid(self, title: str) -> str:
        query = urllib.parse.urlencode({"type": "dash-db", "query": title})
        results = self.request(f"/api/search?{query}")
        exact = [item for item in results if _normalise(item.get("title")) == _normalise(title)]
        if len(exact) != 1:
            raise GrafanaError(
                f"Se esperó un dashboard titulado exactamente {title!r} y se encontraron {len(exact)}"
            )
        return str(exact[0]["uid"])

    def get_dashboard(self, uid: str) -> dict:
        safe_uid = urllib.parse.quote(uid, safe="")
        result = self.request(f"/api/dashboards/uid/{safe_uid}")
        if not isinstance(result, dict) or not isinstance(result.get("dashboard"), dict):
            raise GrafanaError("Grafana no devolvió un dashboard válido")
        return result

    def save_dashboard(self, model: dict, meta: dict) -> dict:
        payload = {
            "dashboard": model,
            "message": "Corrige brillo horario, cobertura nubosa, viento y paneles duplicados",
            "overwrite": True,
        }
        folder_uid = meta.get("folderUid")
        if folder_uid:
            payload["folderUid"] = folder_uid
        return self.request("/api/dashboards/db", method="POST", body=payload)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Corrige el dashboard Grafana All-Sky mediante su API, sin editar paneles a mano."
    )
    parser.add_argument("--url", default=os.environ.get("GRAFANA_URL"), help="URL HTTPS de Grafana")
    parser.add_argument("--uid", help="UID del dashboard (segmento posterior a /d/ en su URL)")
    parser.add_argument("--title", default=DASHBOARD_TITLE, help="Título exacto si no se indica --uid")
    parser.add_argument(
        "--dry-run",
        type=Path,
        metavar="SALIDA_JSON",
        help="No guarda en Grafana; escribe el dashboard corregido en este archivo",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    url = args.url or input("URL HTTPS de Grafana: ").strip()
    token = os.environ.get("GRAFANA_SERVICE_ACCOUNT_TOKEN") or getpass.getpass(
        "Token temporal de cuenta de servicio (no se mostrará ni guardará): "
    )
    try:
        client = GrafanaClient(url, token)
        uid = args.uid or client.find_uid(args.title)
        current = client.get_dashboard(uid)
        patched, summary = patch_dashboard(current["dashboard"])
        if args.dry_run:
            args.dry_run.write_text(
                json.dumps(patched, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"Dashboard corregido escrito en {args.dry_run}")
        else:
            result = client.save_dashboard(patched, current.get("meta", {}))
            print(f"Dashboard actualizado: {result.get('url', uid)}")
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except (GrafanaError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
