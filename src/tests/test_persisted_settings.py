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
