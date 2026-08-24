from app import config
from app.modules.backup import _night_backup_filters
from app.modules.noches import NightPaths, migrate_legacy_meteor_candidates
from estacion_allsky.meteor_video_detection import _source_video_paths


def _paths(tmp_path) -> NightPaths:
    root = tmp_path / "2030-01-05"
    return NightPaths(
        "2030-01-05", root, root / "datos", root / "imagenes", root / "productos"
    )


def test_backup_excludes_only_root_raw_video_folders(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "METEOR_DETECTION_ENABLED", True)
    monkeypatch.setattr(config, "METEOR_VIDEO_DETECTION_ENABLED", True)
    patterns, _markers = _night_backup_filters(_paths(tmp_path))

    assert "/videos/**" in patterns
    assert "/videos_meteoros/**" in patterns
    assert "/Candidatos_meteoros/**" in patterns
    assert "productos/Candidatos_meteoros/**" in patterns


def test_backup_includes_committed_root_candidates(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "METEOR_DETECTION_ENABLED", True)
    monkeypatch.setattr(config, "METEOR_VIDEO_DETECTION_ENABLED", True)
    paths = _paths(tmp_path)
    (paths.meteor_candidates / "videos").mkdir(parents=True)
    (paths.meteor_candidates / "deteccion_meteoros.ok").touch()
    (paths.meteor_candidates / "videos" / "deteccion_videos_meteoros.ok").touch()

    patterns, missing = _night_backup_filters(paths)

    assert not missing
    assert "/Candidatos_meteoros/**" not in patterns
    assert "productos/Candidatos_meteoros/**" in patterns


def test_detector_reads_new_and_legacy_raw_folders_without_duplicate_names(
    tmp_path,
) -> None:
    paths = _paths(tmp_path)
    current = paths.root / config.METEOR_VIDEO_OPERATION_ROOT_NAME
    legacy = paths.root / config.METEOR_VIDEO_LEGACY_ROOT_NAMES[0]
    current.mkdir(parents=True)
    legacy.mkdir(parents=True)
    (current / "video_20300105_220000.mp4").touch()
    (legacy / "video_20300105_220000.mp4").touch()
    (legacy / "video_20300105_220200.mp4").touch()

    found = _source_video_paths(paths)

    assert [path.name for path in found] == [
        "video_20300105_220000.mp4",
        "video_20300105_220200.mp4",
    ]
    assert found[0].parent == current


def test_legacy_candidate_directory_migrates_to_night_root(tmp_path) -> None:
    paths = _paths(tmp_path)
    paths.legacy_meteor_candidates.mkdir(parents=True)
    marker = paths.legacy_meteor_candidates / "deteccion_meteoros.ok"
    marker.touch()

    assert migrate_legacy_meteor_candidates(paths) is True
    assert not paths.legacy_meteor_candidates.exists()
    assert (paths.meteor_candidates / marker.name).is_file()
    assert migrate_legacy_meteor_candidates(paths) is False
