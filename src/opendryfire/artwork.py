"""Local dimensioned artwork presets; no camera or scoring semantics."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .storage import atomic_write_json
from .artwork_geometry import ArtworkElement, validate_elements, duplicate_elements

SCHEMA_VERSION = 3
MAX_PIXELS = 40_000_000
MAX_SOURCE_BYTES = 100_000_000
EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".gif"}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,79}\Z")
_VALUE = re.compile(
    r"\s*(?:(\d+(?:\.\d+)?)\s+)?(\d+)/(\d+)\s*(mm|cm|m|in|inch|inches|\"|ft|feet|')?\s*\Z"
    r"|\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|in|inch|inches|\"|ft|feet|')\s*\Z",
    re.IGNORECASE,
)
_UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0,
            "in": 25.4, "inch": 25.4, "inches": 25.4, '"': 25.4,
            "ft": 304.8, "feet": 304.8, "'": 304.8}


def parse_measurement(text: str) -> float:
    """Return positive millimetres; never guess an omitted unit."""
    match = _VALUE.fullmatch(text)
    if not match:
        raise ValueError("Enter a positive measurement with a unit, e.g. 1 3/8 in or 35 mm.")
    whole, numerator, denominator, fractional_unit, decimal, decimal_unit = match.groups()
    unit = (fractional_unit or decimal_unit or "").lower()
    if not unit:
        raise ValueError("Measurement unit is required (mm, cm, m, in or ft).")
    if numerator is not None:
        bottom = int(denominator)
        if bottom == 0:
            raise ValueError("Fraction denominator must be greater than zero.")
        value = float(whole or 0) + int(numerator) / bottom
    else:
        value = float(decimal)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Measurement must be finite and greater than zero.")
    result = value * _UNIT_MM[unit]
    if not math.isfinite(result):
        raise ValueError("Measurement is too large.")
    return result


def validate_source(path: Path, width: int, height: int) -> str:
    path = Path(path)
    if path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Choose a PNG, JPEG, BMP or GIF image.")
    if type(width) is not int or type(height) is not int or not 0 < width <= MAX_PIXELS or not 0 < height <= MAX_PIXELS or width * height > MAX_PIXELS:
        raise ValueError("Decoded image exceeds the 40 megapixel limit or has invalid dimensions.")
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("Image file exceeds the 100 MB limit.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Dimension:
    text: str
    span_px: float
    confirmed: bool = False

    @property
    def millimetres(self) -> float:
        return parse_measurement(self.text)

    def validate(self) -> None:
        if (type(self.text) is not str or type(self.confirmed) is not bool or
                type(self.span_px) not in (int, float) or
                not math.isfinite(self.span_px) or self.span_px <= 0):
            raise ValueError("Measurement pixel span must be finite and positive.")
        self.millimetres


@dataclass(frozen=True)
class ArtworkPreset:
    name: str
    source_path: str
    fingerprint: str
    image_size: tuple[int, int]
    not_to_scale: bool
    horizontal: Dimension | None = None
    vertical: Dimension | None = None
    version: int = SCHEMA_VERSION
    horizontal_points: tuple[tuple[float, float], tuple[float, float]] | None = None
    vertical_points: tuple[tuple[float, float], tuple[float, float]] | None = None
    geometry: tuple[ArtworkElement, ...] = ()

    def validate(self) -> None:
        if type(self.name) is not str or not _NAME.fullmatch(self.name):
            raise ValueError("Preset name must be 1–80 letters, numbers, spaces, _ or -.")
        if (type(self.source_path) is not str or type(self.fingerprint) is not str or
                not Path(self.source_path).is_absolute() or
                not re.fullmatch(r"[0-9a-f]{64}", self.fingerprint)):
            raise ValueError("Preset needs an absolute source path and SHA-256 fingerprint.")
        w, h = self.image_size
        if type(w) is not int or type(h) is not int or not (0 < w and 0 < h and w * h <= MAX_PIXELS):
            raise ValueError("Preset image dimensions are invalid.")
        if (type(self.not_to_scale) is not bool or type(self.version) is not int or
                self.version not in (1, 2, SCHEMA_VERSION)):
            raise ValueError("Unsupported preset version or scale mode.")
        validate_elements(self.geometry)
        for pair in (self.horizontal_points, self.vertical_points):
            if pair is not None:
                if (len(pair) != 2 or any(len(point) != 2 or
                    not all(type(value) in (int, float) and math.isfinite(value) for value in point) or
                    not (0 <= point[0] <= w and 0 <= point[1] <= h) for point in pair) or
                    math.dist(*pair) <= 0):
                    raise ValueError("Measurement endpoints must be distinct points on the source image.")
        for dimension in (self.horizontal, self.vertical):
            if dimension is not None:
                dimension.validate()
                if not dimension.confirmed:
                    raise ValueError("Confirm or correct every retained measurement before saving.")
        if not self.not_to_scale:
            if self.horizontal is None or self.vertical is None:
                raise ValueError("Scaled drawings require confirmed horizontal and vertical spans.")
            x_scale = self.horizontal.millimetres / self.horizontal.span_px
            y_scale = self.vertical.millimetres / self.vertical.span_px
            error = abs(x_scale - y_scale) / max(x_scale, y_scale)
            if error > 0.02:
                raise ValueError(f"Drawing scales disagree by {error:.1%}; check dimensions or mark not to scale.")

    @property
    def millimetres_per_pixel(self) -> float | None:
        self.validate()
        if self.not_to_scale:
            return None
        assert self.horizontal is not None and self.vertical is not None
        return (self.horizontal.millimetres / self.horizontal.span_px +
                self.vertical.millimetres / self.vertical.span_px) / 2

    def source_problem(self) -> str | None:
        try:
            fingerprint = validate_source(Path(self.source_path), *self.image_size)
        except (OSError, ValueError):
            return "Source image is missing or unreadable; locate the original file."
        if fingerprint != self.fingerprint:
            return "Source image changed; review measurements and confirm the replacement."
        return None

    def to_dict(self) -> dict:
        self.validate()
        def encode(value: Dimension | None) -> dict | None:
            return None if value is None else {"text": value.text, "span_px": value.span_px,
                                                "confirmed": value.confirmed}
        return {"version": SCHEMA_VERSION, "name": self.name, "source_path": self.source_path,
                "fingerprint": self.fingerprint, "image_size": list(self.image_size),
                "not_to_scale": self.not_to_scale, "horizontal": encode(self.horizontal),
                "vertical": encode(self.vertical),
                "horizontal_points": self.horizontal_points, "vertical_points": self.vertical_points,
                "geometry": [item.to_dict() for item in self.geometry]}

    @classmethod
    def from_dict(cls, data: object) -> "ArtworkPreset":
        base = {"version", "name", "source_path", "fingerprint", "image_size", "not_to_scale", "horizontal", "vertical"}
        extra = {"horizontal_points", "vertical_points", "geometry"}
        if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] not in (1, 2, SCHEMA_VERSION):
            raise ValueError("Preset version is unsupported.")
        if set(data) != base | (extra if data["version"] >= 2 else set()):
            raise ValueError("Preset has an invalid schema.")
        def decode(value: object) -> Dimension | None:
            if value is None:
                return None
            if not isinstance(value, dict) or set(value) != {"text", "span_px", "confirmed"} or type(value["confirmed"]) is not bool or type(value["span_px"]) not in (int, float) or type(value["text"]) is not str:
                raise ValueError("Preset measurement is invalid.")
            return Dimension(**value)
        size = data["image_size"]
        if not isinstance(size, list) or len(size) != 2:
            raise ValueError("Preset image dimensions are invalid.")
        if type(data["name"]) is not str or type(data["source_path"]) is not str or type(data["fingerprint"]) is not str or type(data["version"]) is not int:
            raise ValueError("Preset fields are invalid.")
        def points(value):
            if value is None:
                return None
            if not isinstance(value, list) or len(value) != 2 or any(not isinstance(p, list) or len(p) != 2 for p in value):
                raise ValueError("Measurement endpoints are invalid.")
            return tuple(tuple(p) for p in value)
        raw_geometry = data.get("geometry", [])
        if not isinstance(raw_geometry, list):
            raise ValueError("Preset geometry is invalid.")
        preset = cls(data["name"], data["source_path"], data["fingerprint"], tuple(size),
                     data["not_to_scale"], decode(data["horizontal"]), decode(data["vertical"]),
                     data["version"], points(data.get("horizontal_points")), points(data.get("vertical_points")),
                     tuple(ArtworkElement.from_dict(item) for item in raw_geometry))
        preset.validate()
        return preset


def presets_dir(root: Path | None = None) -> Path:
    return (root if root is not None else Path.home() / ".dryfire") / "artwork-presets"


def preset_path(name: str, root: Path | None = None) -> Path:
    if not _NAME.fullmatch(name):
        raise ValueError("Invalid preset name.")
    return presets_dir(root) / f"{name}.json"


def list_presets(root: Path | None = None) -> list[str]:
    return sorted((path.stem for path in presets_dir(root).glob("*.json") if _NAME.fullmatch(path.stem)), key=str.casefold)


def save_preset(preset: ArtworkPreset, root: Path | None = None) -> None:
    atomic_write_json(preset_path(preset.name, root), preset.to_dict())
    try:
        preset_path(preset.name, root).with_suffix(".endpoints.json").unlink(missing_ok=True)
    except OSError:
        pass  # Schema 2 is authoritative; a leftover companion is ignored.


def load_preset(name: str, root: Path | None = None) -> ArtworkPreset:
    preset = ArtworkPreset.from_dict(json.loads(preset_path(name, root).read_text(encoding="utf-8")))
    companion = preset_path(name, root).with_suffix(".endpoints.json")
    if preset.version == 1 and companion.exists():
        data = json.loads(companion.read_text(encoding="utf-8"))
        if data.get("fingerprint") != preset.fingerprint or data.get("image_size") != list(preset.image_size):
            raise ValueError("Companion endpoints do not match the preset source image.")
        endpoints = data.get("endpoints")
        if not isinstance(endpoints, dict) or set(endpoints) - {"horizontal", "vertical"}:
            raise ValueError("Companion endpoints are invalid.")
        values = {}
        for axis, pair in endpoints.items():
            if not isinstance(pair, list) or len(pair) != 2 or any(not isinstance(p, list) or len(p) != 2 for p in pair):
                raise ValueError("Companion endpoints are invalid.")
            values[f"{axis}_points"] = tuple(tuple(point) for point in pair)
        preset = replace(preset, **values)
        preset.validate()
    return preset


def duplicate_preset(name: str, new_name: str, root: Path | None = None) -> ArtworkPreset:
    destination = preset_path(new_name, root)
    if destination.exists():
        raise ValueError("Destination preset already exists.")
    original = load_preset(name, root)
    copy = replace(original, name=new_name, version=SCHEMA_VERSION,
                   geometry=duplicate_elements(original.geometry))
    save_preset(copy, root)
    return copy


def delete_preset(name: str, root: Path | None = None) -> None:
    preset_path(name, root).unlink()
    try:
        preset_path(name, root).with_suffix(".endpoints.json").unlink(missing_ok=True)
    except OSError:
        pass

def seed_uspsa_preset(root: Path | None = None) -> None:
    """Create a USPSA artwork preset if one is not already saved.

    Writes a reference image and a preset with the official zone rectangles so
    the Target Library can duplicate and edit it like the IDPA preset.
    """
    import hashlib
    base = root if root is not None else Path.home() / ".dryfire"
    images = base / "artwork-images"
    images.mkdir(parents=True, exist_ok=True)
    image_path = images / "uspsa.png"
    # 100 px per inch. Overall 17.72 x 29.53 in.
    ppi = 40
    W, H = int(17.72 * ppi), int(29.53 * ppi)
    import numpy as np
    img = np.full((H, W, 3), 245, np.uint8)
    import cv2
    cv2.rectangle(img, (0, 0), (W - 1, H - 1), (196, 154, 108), -1)
    # Head box
    head_w, head_h = int(5.91 * ppi), int(5.91 * ppi)
    hx = (W - head_w) // 2
    cv2.rectangle(img, (hx, 0), (hx + head_w, head_h), (210, 170, 120), 2)
    image_path.write_bytes(cv2.imencode(".png", img)[1].tobytes())
    digest = hashlib.sha256(image_path.read_bytes()).hexdigest()

    def rect(name, cx_in, cy_in, w_in, h_in, points):
        cx, cy = cx_in * ppi, (29.53 / 2 - cy_in) * ppi
        hw, hh = w_in * ppi / 2, h_in * ppi / 2
        return {
            "key": name, "kind": "rect",
            "points_px": [[cx - hw, cy - hh], [cx + hw, cy - hh],
                          [cx + hw, cy + hh], [cx - hw, cy + hh]],
            "area_name": name, "default_arcade_points": points,
            "parent_id": None, "symmetry": "none", "rotation_deg": 0.0, "cutout": False, "group_id": None, "visible": True, "locked": False,
        }
    geometry = [
        rect("head", 0, 29.53 / 2 - 2.955, 5.91, 5.91, 5),
        rect("A-head", 0, 29.53 / 2 - 2.955, 3.94, 4.0, 5),
        rect("A", 0, 2.0, 5.91, 11.02, 5),
        rect("C", 0, 0.0, 11.81, 17.72, 3),
        rect("D", 0, -1.0, 17.72, 24.0, 1),
    ]
    preset = {
        "version": 3, "name": "USPSA",
        "source_path": str(image_path.resolve()),
        "fingerprint": digest,
        "image_size": [W, H],
        "not_to_scale": False,
        "horizontal": {"text": '17.72"', "span_px": float(W), "confirmed": True},
        "vertical": {"text": '29.53"', "span_px": float(H), "confirmed": True},
        "horizontal_points": None,
        "vertical_points": None,
        "geometry": geometry,
    }
    presets_dir(base).mkdir(parents=True, exist_ok=True)
    preset_path("USPSA", base).write_text(json.dumps(preset, indent=2), encoding="utf-8")

def seed_idpa_preset(root: Path | None = None) -> None:
    """Write the official IDPA artwork preset, replacing any existing one.

    Dimensions from the IDPA rule book: 18 1/8" x 30 3/4", head box 6" x 6",
    head -0 circle 4" diameter, body -0 circle 8" diameter.
    """
    import hashlib
    base = root if root is not None else Path.home() / ".dryfire"
    images = base / "artwork-images"
    images.mkdir(parents=True, exist_ok=True)
    image_path = images / "idpa.png"
    ppi = 40
    W_in, H_in = 18.125, 30.75
    W, H = int(W_in * ppi), int(H_in * ppi)
    import numpy as np
    import cv2
    img = np.full((H, W, 3), 245, np.uint8)
    cv2.rectangle(img, (0, 0), (W - 1, H - 1), (196, 154, 108), -1)
    image_path.write_bytes(cv2.imencode(".png", img)[1].tobytes())
    digest = hashlib.sha256(image_path.read_bytes()).hexdigest()

    def rect(name, cx_in, cy_in, w_in, h_in):
        cx = (cx_in + W_in / 2) * ppi
        cy = (H_in / 2 - cy_in) * ppi
        hw, hh = w_in * ppi / 2, h_in * ppi / 2
        return {
            "key": name, "kind": "rect",
            "points_px": [[cx - hw, cy - hh], [cx + hw, cy - hh],
                          [cx + hw, cy + hh], [cx - hw, cy + hh]],
            "area_name": name, "default_arcade_points": 0,
            "parent_id": None, "symmetry": "none", "rotation_deg": 0.0, "cutout": False, "group_id": None, "visible": True, "locked": False,
        }

    def circle(name, cx_in, cy_in, r_in):
        cx = (cx_in + W_in / 2) * ppi
        cy = (H_in / 2 - cy_in) * ppi
        r = r_in * ppi
        return {
            "key": name, "kind": "circle",
            "points_px": [[cx, cy], [cx + r, cy]],
            "area_name": name, "default_arcade_points": 0,
            "parent_id": None, "symmetry": "none", "rotation_deg": 0.0, "cutout": False, "group_id": None, "visible": True, "locked": False,
        }

    head_cy = H_in / 2 - 3.0
    geometry = [
        rect("head-box", 0, head_cy, 6.0, 6.0),
        circle("head-0", 0, head_cy, 2.0),
        circle("body-0", 0, 2.0, 4.0),
        rect("body-1", 0, 0.0, 12.0, 16.0),
        rect("outer-3", 0, -1.0, 17.375, 24.0),
    ]
    preset = {
        "version": 3, "name": "IDPA",
        "source_path": str(image_path.resolve()),
        "fingerprint": digest,
        "image_size": [W, H],
        "not_to_scale": False,
        "horizontal": {"text": '18 1/8"', "span_px": float(W), "confirmed": True},
        "vertical": {"text": '30 3/4"', "span_px": float(H), "confirmed": True},
        "horizontal_points": None,
        "vertical_points": None,
        "geometry": geometry,
    }
    presets_dir(base).mkdir(parents=True, exist_ok=True)
    preset_path("IDPA", base).write_text(json.dumps(preset, indent=2), encoding="utf-8")
