from __future__ import annotations

import importlib.util
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_example_profile_covers_every_config_environment_key():
    code = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    keys = set(re.findall(r"ESTACION_ALLSKY_[A-Z0-9_]+", code))
    profile = (ROOT / "configuracion" / "estacion-allsky.env.example").read_text(encoding="utf-8")
    profile_keys = {
        line.split("=", 1)[0].strip()
        for line in profile.splitlines()
        if line.strip().startswith("ESTACION_ALLSKY_") and "=" in line
    }
    assert keys <= profile_keys


def test_private_runtime_profile_is_not_distributed():
    assert not (ROOT / "configuracion" / "estacion-allsky.env").exists()
    assert not (ROOT / "runtime").exists()


def test_publication_audit_passes_the_versioned_tree():
    checker = load_module("publication_check", ROOT / "scripts" / "check_publication.py")
    assert checker.scan() == []


def test_original_station_identifiers_are_absent():
    forbidden = re.compile(
        "|".join(("g" + "áldar", "gran" + " canaria", "atlantic/" + "canary", "astro" + "berry")),
        re.IGNORECASE,
    )
    findings = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in {".git", ".venv", "__pycache__", ".pytest_cache"} for part in path.parts):
            continue
        if path == ROOT / "scripts" / "check_publication.py" or path.suffix.lower() in {".pyc", ".pyo"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if forbidden.search(text):
            findings.append(str(path.relative_to(ROOT)))
    assert not findings, "Identificadores originales: " + ", ".join(findings)


def test_public_defaults_disable_remote_backup(monkeypatch):
    monkeypatch.delenv("ESTACION_ALLSKY_ENABLE_GDRIVE_BACKUP", raising=False)
    config = load_module("public_config", ROOT / "app" / "config.py")
    assert config.ENABLE_GDRIVE_BACKUP is False
    assert config.IMAGE_ROTATION_DEGREES == 0.0


def test_calibration_station_file_is_validated():
    launcher = load_module(
        "calibrate_geometry", ROOT / "tools" / "calibration" / "geometria" / "calibrate_geometry.py"
    )
    station = launcher.load_station(
        ROOT / "tools" / "calibration" / "geometria" / "station.example.json"
    )
    assert station["timezone"] == "UTC"
    assert station["latitude_deg"] == 0.0


def test_system_templates_are_fully_rendered(tmp_path):
    renderer = load_module("render_system_files", ROOT / "system" / "render_system_files.py")
    sources = (
        ROOT / "system" / "estacion-allsky.service.example",
        ROOT / "system" / "estacion-allsky-logrotate.conf",
        ROOT / "grafana_cloud" / "systemd" / "grafana-cloud-observatory.service",
        ROOT / "grafana_cloud" / "systemd" / "grafana-cloud-images.service",
    )
    for source in sources:
        target = tmp_path / source.name
        renderer.render(source, target, "/opt/estacion-allsky", "allsky", "/opt/estacion-allsky/.venv/bin/python")
        text = target.read_text(encoding="utf-8")
        assert "@PROJECT_ROOT@" not in text
        assert "@SERVICE_USER@" not in text
        assert "@PYTHON@" not in text
        assert "/opt/estacion-allsky" in text


def test_local_markdown_links_resolve():
    missing: list[str] = []
    link_pattern = re.compile(r"\[[^]]+\]\(([^)]+)\)")
    for document in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        for target in link_pattern.findall(document.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#")):
                continue
            clean_target = target.split("#", 1)[0]
            if clean_target and not (document.parent / clean_target).resolve().exists():
                missing.append(f"{document.relative_to(ROOT)} -> {target}")
    assert not missing, "Enlaces locales inexistentes:\n" + "\n".join(missing)
