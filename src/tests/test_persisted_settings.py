import json

import pytest

from opendryfire import cli
from opendryfire.audio import OnsetConfig
from opendryfire.session import Session


def test_missing_preferences_keep_default_behavior(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    assert cli._prefs() == {}


def test_preferences_accept_existing_valid_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "config.json").write_text(json.dumps({"camera": 1, "vault": str(tmp_path), "vault_sessions": "sessions"}))
    assert cli._prefs()["camera"] == 1


@pytest.mark.parametrize("payload", ["[]", "{broken", '{"camera": -1}', '{"vault": 3}'])
def test_preferences_reject_malformed_or_invalid_settings(monkeypatch, tmp_path, payload):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "config.json").write_text(payload)
    with pytest.raises(ValueError, match="config.json"):
        cli._prefs()


def test_audio_missing_file_keeps_defaults(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    assert cli._load_onset_config() == OnsetConfig()


@pytest.mark.parametrize("payload", ['[]', '{bad', '{"ratio": NaN}', '{"warmup_blocks": 1.5}'])
def test_audio_rejects_invalid_saved_settings(monkeypatch, tmp_path, payload):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    (tmp_path / "audio.json").write_text(payload)
    with pytest.raises(ValueError, match="audio.json"):
        cli._load_onset_config()


def test_session_rejects_invalid_metadata_but_loads_legacy_optional_fields(tmp_path):
    path = tmp_path / "session.json"
    path.write_text(json.dumps({"block": "B", "started": "2026-01-01", "setup_key": "x", "target_name": "Target", "scale": 1, "stand_distance_ft": 9, "sim_distance_yd": 15}))
    assert Session.load(path).block == "B"
    data = json.loads(path.read_text())
    data["scale"] = float("inf")
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="session scale"):
        Session.load(path)


def test_session_save_failure_preserves_existing_file(monkeypatch, tmp_path):
    from opendryfire import storage

    path = tmp_path / "session.json"
    path.write_text('{"original": true}')
    session = Session(block="B", started="2026-01-01", setup_key="x", target_name="T", scale=1, stand_distance_ft=9, sim_distance_yd=15)
    monkeypatch.setattr(storage.json, "dump", lambda *a, **k: (_ for _ in ()).throw(OSError("simulated interruption")))
    with pytest.raises(OSError):
        session.save(path)
    assert path.read_text() == '{"original": true}'
    assert not list(tmp_path.glob("*.tmp"))


def test_atomic_settings_replace_preserves_posix_mode(tmp_path):
    import os
    import stat
    from opendryfire.storage import atomic_write_json

    path = tmp_path / "config.json"
    path.write_text('{}')
    if os.name != "nt":
        path.chmod(0o640)
    atomic_write_json(path, {"ok": True})
    assert json.loads(path.read_text()) == {"ok": True}
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_atomic_json_replace_failure_preserves_existing_and_cleans_temp(monkeypatch, tmp_path):
    from opendryfire import storage

    path = tmp_path / "settings.json"
    path.write_text('{"old": true}')
    monkeypatch.setattr(storage.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("replace failed")))
    with pytest.raises(OSError, match="replace failed"):
        storage.atomic_write_json(path, {"new": True})
    assert path.read_text() == '{"old": true}'
    assert list(tmp_path.iterdir()) == [path]


def test_vault_rechecks_symlink_escape_before_write(tmp_path):
    from opendryfire.vault import VaultPaths

    root, outside = tmp_path / "vault", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    try:
        (root / "sessions").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"host does not permit symlink creation: {exc}")
    paths = VaultPaths(root, session_folder="sessions")
    with pytest.raises(ValueError, match="outside"):
        paths._recheck_destination(root / "sessions" / "note.md", "vault session note")
    assert not list(outside.iterdir())
