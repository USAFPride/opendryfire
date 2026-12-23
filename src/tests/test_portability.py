from datetime import date

from opendryfire.session import Rep, Session, ShotRecord
from opendryfire.targets import ScaledTarget, TARGETS
from opendryfire.vault import VaultPaths, append_to_tracker, session_note


def test_tracker_date_format_is_platform_independent(monkeypatch, tmp_path):
    class FixedDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 3)

    monkeypatch.setattr("opendryfire.vault.date", FixedDate)
    target = ScaledTarget(TARGETS["uspsa"], scale=1, stand_distance_ft=15)
    session = Session(
        block="F15", started="2026-12-03T12:00:00", setup_key="f-15",
        target_name="Metric — 測試", scale=1, stand_distance_ft=15,
        sim_distance_yd=15, reps=[Rep(index=0, shots=[ShotRecord(
            index=0, x=0, y=0, zone="A", points=5, t=1.0,
        )])],
    )
    paths = VaultPaths(root=tmp_path / "設定-δοκιμή")

    _, line = append_to_tracker(session, target, paths)

    assert line.startswith("- 12/3/2026 — ")
    assert line in paths.tracker.read_text(encoding="utf-8")


def test_session_json_round_trips_unicode_in_isolated_path(tmp_path):
    session = Session(
        block="F15", started="2026-12-03T12:00:00", setup_key="f-15",
        target_name="\u6e2c\u8a66 \u2014 \u039a\u03b1\u03bb\u03b7\u03bc\u03ad\u0441\u03b1", scale=1, stand_distance_ft=15,
        sim_distance_yd=15, notes="caf\u00e9 \u2014 \u6771\u4eac \u2014 \U0001f525",
    )
    path = tmp_path / "\u914d\u7f6e-\u0434\u0430\u043d\u043d\u044b\u0435" / "session.json"

    session.save(path)
    loaded = Session.load(path)

    assert path.exists()
    assert loaded.target_name == session.target_name
    assert loaded.notes == session.notes
