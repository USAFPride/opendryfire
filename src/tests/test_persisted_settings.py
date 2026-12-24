import json

import pytest

from opendryfire import cli
from opendryfire.audio import OnsetConfig
from opendryfire.session import Rep, Session, ShotRecord, sessions_dir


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


def _synthetic_session() -> Session:
    """A non-training record for persistence and report tests."""
    return Session(
        block="Synthetic A", started="2026-03-04T05:06:07", setup_key="missing-test-setup",
        target_name="Synthetic target", scale=0.2, stand_distance_ft=9,
        sim_distance_yd=15, finished="2026-03-04T05:07:08",
        notes="Unicode: café / 東京",
        reps=[
            Rep(index=1, par=2.0, first_shot_time=1.25, valid=True, note="synthetic rep",
                shots=[ShotRecord(index=1, x=-0.25, y=0.5, zone="A", points=5,
                                  t=1.25, split=None, drift_px=0.4, frames=3, paired=True)]),
            Rep(index=2, valid=False, note="synthetic discarded rep"),
        ],
        par_history=[2.5, 2.0],
    )


def test_session_nested_round_trip_and_reload_after_application_restart(tmp_path):
    root = tmp_path / "profile with spaces"
    path = sessions_dir(root) / "synthetic-session.json"
    original = _synthetic_session()
    original.save(path)

    # A fresh load models a new process opening the durable path.
    restored = Session.load(path)
    reloaded = Session.load(path)
    assert restored.to_dict() == original.to_dict()
    assert reloaded.to_dict() == restored.to_dict()
    assert reloaded.reps[0].shots[0].x == -0.25
    assert reloaded.reps[1].valid is False
    assert reloaded.par_history == [2.5, 2.0]


def test_session_round_trip_under_unicode_directory_and_filename(tmp_path):
    path = tmp_path / "sesión 東京" / "résumé-保存.json"
    original = _synthetic_session()
    original.save(path)
    assert Session.load(path).to_dict() == original.to_dict()


@pytest.mark.parametrize("payload", [
    "not json", "[]", '{"block":"B"}',
    '{"block":"B","started":"x","setup_key":"x","target_name":"T",'
    '"scale":1,"stand_distance_ft":9,"sim_distance_yd":15,"reps":[null]}',
    '{"block":"B","started":"x","setup_key":"x","target_name":"T",'
    '"scale":1,"stand_distance_ft":9,"sim_distance_yd":15,"reps":[{"index":1,"shots":[{"index":1}]}]}',
    '{"block":"B","started":"x","setup_key":"x","target_name":"T",'
    '"scale":1,"stand_distance_ft":9,"sim_distance_yd":15,"unexpected":true}',
])
def test_session_load_rejects_malformed_nested_records(tmp_path, payload):
    path = tmp_path / "bad-session.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError):
        Session.load(path)


def test_report_generates_summary_from_saved_synthetic_sessions(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "ROOT", tmp_path / "user data")
    path = sessions_dir(cli.ROOT) / "synthetic-session.json"
    _synthetic_session().save(path)
    args = type("Args", (), {"limit": 10})()

    assert cli.cmd_report(args) == 0
    report = capsys.readouterr().out
    assert "Synthetic A" in report
    assert "2" in report
    assert "1/1" in report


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
