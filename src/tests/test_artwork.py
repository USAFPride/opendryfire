"""General-purpose drawing presets have no calibration or scoring dependency."""

import json
from dataclasses import replace

import pytest

from opendryfire.artwork import (
    ArtworkPreset, Dimension, delete_preset, duplicate_preset, list_presets,
    load_preset, parse_measurement, preset_path, save_preset, validate_source,
)


@pytest.mark.parametrize(("text", "millimetres"), [
    ("25.4 mm", 25.4), ("2.54 cm", 25.4), ("0.0254 m", 25.4),
    ('1"', 25.4), ("1 in", 25.4), ("0.5 inch", 12.7),
    ("1/2 in", 12.7), ("1 3/8 in", 34.925), ("1.5 ft", 457.2),
])
def test_parse_measurement(text, millimetres):
    assert parse_measurement(text) == pytest.approx(millimetres)


@pytest.mark.parametrize("text", ["12", "0 mm", "-2 in", "1/0 in", "1/2",
                                      "1,5 mm", "nan mm", "1 mm extra", "2 px"])
def test_reject_ambiguous_or_invalid_measurements(text):
    with pytest.raises(ValueError):
        parse_measurement(text)


def _preset(tmp_path, *, not_to_scale=False):
    source = tmp_path / "drawing.png"
    source.write_bytes(b"fixture")
    return ArtworkPreset("Drawing one", str(source.resolve()),
                         validate_source(source, 200, 100), (200, 100),
                         not_to_scale, Dimension("50 mm", 100, True),
                         Dimension("25 mm", 50, True))


def test_scale_confirmation_consistency_and_not_to_scale(tmp_path):
    preset = _preset(tmp_path)
    assert preset.millimetres_per_pixel == pytest.approx(0.5)
    with pytest.raises(ValueError, match="Confirm"):
        replace(preset, horizontal=Dimension("50 mm", 100)).validate()
    with pytest.raises(ValueError, match="disagree"):
        replace(preset, vertical=Dimension("40 mm", 50, True)).validate()
    assert replace(preset, not_to_scale=True,
                   vertical=Dimension("40 mm", 50, True)).millimetres_per_pixel is None
    with pytest.raises(ValueError, match="require"):
        replace(preset, vertical=None).validate()


def test_versioned_preset_crud_and_source_fingerprint(tmp_path):
    preset = _preset(tmp_path)
    save_preset(preset, tmp_path)
    assert json.loads(preset_path(preset.name, tmp_path).read_text())["version"] == 1
    assert load_preset(preset.name, tmp_path) == preset
    assert list_presets(tmp_path) == ["Drawing one"]
    assert duplicate_preset(preset.name, "Drawing copy", tmp_path).name == "Drawing copy"
    with pytest.raises(ValueError, match="already exists"):
        duplicate_preset(preset.name, "Drawing copy", tmp_path)
    edited = replace(preset, horizontal=Dimension("2 in", 101.6, True),
                     vertical=Dimension("1 in", 50.8, True))
    save_preset(edited, tmp_path)
    assert load_preset(preset.name, tmp_path) == edited
    with pytest.raises(ValueError):
        load_preset("../escape", tmp_path)
    delete_preset("Drawing copy", tmp_path)
    assert list_presets(tmp_path) == ["Drawing one"]


def test_invalid_schema_and_source_limits(tmp_path):
    preset = _preset(tmp_path)
    data = preset.to_dict()
    data["version"] = 2
    with pytest.raises(ValueError, match="version"):
        ArtworkPreset.from_dict(data)
    data = preset.to_dict()
    data["extra"] = 1
    with pytest.raises(ValueError, match="schema"):
        ArtworkPreset.from_dict(data)
    with pytest.raises(ValueError, match="megapixel"):
        validate_source(tmp_path / "drawing.png", 10000, 10000)
    with pytest.raises(ValueError, match="PNG"):
        validate_source(tmp_path / "drawing.svg", 100, 100)


def test_source_change_and_missing_source_are_reported(tmp_path):
    preset = _preset(tmp_path)
    assert preset.source_problem() is None
    source = tmp_path / "drawing.png"
    source.write_bytes(b"different image bytes")
    assert "changed" in preset.source_problem()
    source.unlink()
    assert "missing" in preset.source_problem()
