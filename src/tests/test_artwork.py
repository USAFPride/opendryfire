"""General-purpose drawing presets have no calibration or scoring dependency."""

import json
from dataclasses import replace

import pytest

from opendryfire.artwork import (
    ArtworkPreset, Dimension, delete_preset, duplicate_preset, list_presets,
    load_preset, parse_measurement, preset_path, save_preset, validate_source,
)
from opendryfire.artwork_geometry import ArtworkElement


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
    assert json.loads(preset_path(preset.name, tmp_path).read_text())["version"] == 3
    assert replace(load_preset(preset.name, tmp_path), version=preset.version) == preset
    assert list_presets(tmp_path) == ["Drawing one"]
    assert duplicate_preset(preset.name, "Drawing copy", tmp_path).name == "Drawing copy"
    with pytest.raises(ValueError, match="already exists"):
        duplicate_preset(preset.name, "Drawing copy", tmp_path)
    edited = replace(preset, horizontal=Dimension("2 in", 101.6, True),
                     vertical=Dimension("1 in", 50.8, True))
    save_preset(edited, tmp_path)
    assert replace(load_preset(preset.name, tmp_path), version=edited.version) == edited
    with pytest.raises(ValueError):
        load_preset("../escape", tmp_path)
    delete_preset("Drawing copy", tmp_path)
    assert list_presets(tmp_path) == ["Drawing one"]


def test_invalid_schema_and_source_limits(tmp_path):
    preset = _preset(tmp_path)
    data = preset.to_dict()
    data["version"] = 4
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


def test_schema_one_companion_endpoints_migrate_on_save(tmp_path):
    preset = _preset(tmp_path)
    legacy = preset.to_dict()
    legacy["version"] = 1
    for key in ("horizontal_points", "vertical_points", "geometry"):
        legacy.pop(key)
    path = preset_path(preset.name, tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(legacy), encoding="utf-8")
    companion = path.with_suffix(".endpoints.json")
    companion.write_text(json.dumps({"fingerprint": preset.fingerprint,
                                     "image_size": [200, 100],
                                     "endpoints": {"horizontal": [[10, 20], [110, 20]]}}), encoding="utf-8")
    migrated = load_preset(preset.name, tmp_path)
    assert migrated.horizontal_points == ((10, 20), (110, 20))
    save_preset(migrated, tmp_path)
    assert not companion.exists()
    assert load_preset(preset.name, tmp_path).horizontal_points == migrated.horizontal_points
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 3


def test_generic_geometry_survives_preset_round_trip(tmp_path):
    shapes = (ArtworkElement("rectangle", "rect", ((10, 10), (80, 60))),
              ArtworkElement("circle", "circle", ((100, 50), (120, 50))),
              ArtworkElement("polygon", "poly", ((10, 10), (40, 10), (30, 30))))
    preset = replace(_preset(tmp_path), geometry=shapes)
    save_preset(preset, tmp_path)
    assert load_preset(preset.name, tmp_path).geometry == shapes
    with pytest.raises(ValueError, match="zero width"):
        ArtworkElement("bad", "rect", ((10, 10), (10, 60))).validate()


def test_schema_two_geometry_defaults_migrate_to_three(tmp_path):
    shape = ArtworkElement("legacy-area-id", "rect", ((10, 10), (80, 60)))
    old = replace(_preset(tmp_path), geometry=(shape,)).to_dict()
    old["version"] = 2
    for element in old["geometry"]:
        for key in ("area_name", "default_arcade_points", "group_id", "visible", "locked"):
            element.pop(key)
    path = preset_path("Drawing one", tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(old), encoding="utf-8")
    loaded = load_preset("Drawing one", tmp_path)
    assert loaded.geometry[0].key == "legacy-area-id"
    assert loaded.geometry[0].area_name == "legacy-area-id"
    assert loaded.geometry[0].default_arcade_points == 0
    save_preset(loaded, tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 3


def test_existing_schema_three_objects_default_to_visible_and_unlocked(tmp_path):
    shape = ArtworkElement("existing-id", "rect", ((10, 10), (80, 60)), area_name="Area")
    data = replace(_preset(tmp_path), geometry=(shape,)).to_dict()
    data["geometry"][0].pop("visible")
    data["geometry"][0].pop("locked")
    loaded = ArtworkPreset.from_dict(data)
    assert loaded.geometry[0].visible is True
    assert loaded.geometry[0].locked is False


def test_duplicate_preset_rekeys_compound_areas_without_changing_defaults(tmp_path):
    parent = ArtworkElement("outer", "rect", ((10, 10), (100, 90)),
                            area_name="Outer", default_arcade_points=25, group_id="group-a")
    child = ArtworkElement("inner", "circle", ((50, 50), (60, 50)),
                           parent_id="outer", cutout=True, area_name="Inner",
                           default_arcade_points=-5, group_id="group-a")
    save_preset(replace(_preset(tmp_path), geometry=(parent, child)), tmp_path)
    copy = duplicate_preset("Drawing one", "Copy", tmp_path)
    assert {item.key for item in copy.geometry}.isdisjoint({"outer", "inner"})
    assert copy.geometry[1].parent_id == copy.geometry[0].key
    assert copy.geometry[0].group_id == copy.geometry[1].group_id != "group-a"
    assert [item.default_arcade_points for item in copy.geometry] == [25, -5]
