"""Reusable generic artwork shapes in source-image pixel coordinates."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass

KINDS = {"rect", "circle", "poly"}
MAX_ELEMENTS = 200
MAX_POINTS = 1000


@dataclass(frozen=True)
class ArtworkElement:
    key: str
    kind: str
    points_px: tuple[tuple[float, float], ...]
    parent_id: str | None = None
    symmetry: str = "none"
    rotation_deg: float = 0.0
    cutout: bool = False
    area_name: str = ""
    default_arcade_points: int = 0
    group_id: str | None = None
    visible: bool = True
    locked: bool = False

    def validate(self) -> None:
        if not isinstance(self.key, str) or not self.key or len(self.key) > 80 or self.kind not in KINDS:
            raise ValueError("Geometry element fields are invalid.")
        if (self.parent_id is not None and not isinstance(self.parent_id, str) or
                self.symmetry not in {"none", "mirror_x", "mirror_y", "mirror_both"} or
                type(self.rotation_deg) not in (int, float) or not math.isfinite(self.rotation_deg) or
                type(self.cutout) is not bool or
                type(self.area_name) is not str or len(self.area_name) > 120 or
                type(self.default_arcade_points) is not int or
                not -10000 <= self.default_arcade_points <= 10000 or
                self.group_id is not None and (type(self.group_id) is not str or not self.group_id) or
                type(self.visible) is not bool or type(self.locked) is not bool):
            raise ValueError("Geometry element options are invalid.")
        expected = 2 if self.kind in {"rect", "circle"} else None
        if (expected is not None and len(self.points_px) != expected or
                expected is None and not 3 <= len(self.points_px) <= MAX_POINTS):
            raise ValueError("Geometry shape needs valid vertices.")
        for point in self.points_px:
            if (not isinstance(point, (tuple, list)) or len(point) != 2 or
                    not all(type(value) in (int, float) and math.isfinite(value) for value in point)):
                raise ValueError("Geometry vertices must be finite pixel coordinates.")
        if self.kind == "rect" and (self.points_px[0][0] == self.points_px[1][0] or
                                      self.points_px[0][1] == self.points_px[1][1]):
            raise ValueError("Rectangle has zero width or height.")
        if self.kind == "circle" and self.points_px[0] == self.points_px[1]:
            raise ValueError("Geometry shape has zero size.")
        if self.kind == "poly":
            area = sum(a[0] * b[1] - b[0] * a[1]
                       for a, b in zip(self.points_px, self.points_px[1:] + self.points_px[:1]))
            if area == 0:
                raise ValueError("Polygon vertices are collinear.")

    def to_dict(self) -> dict:
        self.validate()
        return {"key": self.key, "kind": self.kind, "points_px": [list(p) for p in self.points_px],
                "parent_id": self.parent_id, "symmetry": self.symmetry,
                "rotation_deg": self.rotation_deg, "cutout": self.cutout,
                "area_name": self.area_name, "default_arcade_points": self.default_arcade_points,
                "group_id": self.group_id, "visible": self.visible, "locked": self.locked}

    @classmethod
    def from_dict(cls, data: object) -> "ArtworkElement":
        base = {"key", "kind", "points_px"}
        extras = {"parent_id", "symmetry", "rotation_deg", "cutout"}
        advanced = extras | {"area_name", "default_arcade_points", "group_id"}
        layers = advanced | {"visible", "locked"}
        if not isinstance(data, dict) or set(data) not in (base, base | extras, base | advanced, base | layers) or not isinstance(data["points_px"], list):
            raise ValueError("Artwork geometry has an invalid schema.")
        if any(not isinstance(p, list) or len(p) != 2 for p in data["points_px"]):
            raise ValueError("Artwork geometry vertices are invalid.")
        item = cls(data["key"], data["kind"], tuple(tuple(p) for p in data["points_px"]),
                   data.get("parent_id"), data.get("symmetry", "none"),
                   data.get("rotation_deg", 0.0), data.get("cutout", False),
                   data.get("area_name", data["key"]), data.get("default_arcade_points", 0),
                   data.get("group_id"), data.get("visible", True), data.get("locked", False))
        item.validate()
        return item


def validate_elements(elements: tuple[ArtworkElement, ...]) -> None:
    if len(elements) > MAX_ELEMENTS:
        raise ValueError("Artwork preset exceeds 200 geometry elements.")
    keys = set()
    for item in elements:
        item.validate()
        if item.key in keys:
            raise ValueError(f"Duplicate geometry name: {item.key}.")
        if item.parent_id is not None and item.parent_id not in keys:
            raise ValueError("Parent region must be defined before its child.")
        keys.add(item.key)


def duplicate_elements(elements: tuple[ArtworkElement, ...]) -> tuple[ArtworkElement, ...]:
    """Copy objects with fresh IDs and remapped compound/group references."""
    from dataclasses import replace

    ids = {item.key: uuid.uuid4().hex for item in elements}
    groups = {item.group_id: uuid.uuid4().hex for item in elements if item.group_id}
    return tuple(replace(item, key=ids[item.key],
                         parent_id=ids.get(item.parent_id, item.parent_id),
                         group_id=groups.get(item.group_id)) for item in elements)
