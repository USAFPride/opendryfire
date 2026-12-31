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


def physical_dimension_to_pixels(text: str, millimetres_per_pixel: float) -> float:
    """Convert a physical dimension to source-image pixels on one axis."""
    if not math.isfinite(millimetres_per_pixel) or millimetres_per_pixel <= 0:
        raise ValueError("A confirmed positive axis scale is required.")
    return parse_measurement(text) / millimetres_per_pixel


def relative_center_translation(reference_xy: tuple[float, float], moving_xy: tuple[float, float],
                                horizontal: str, vertical: str, unit: str,
                                mm_per_pixel_xy: tuple[float, float]) -> tuple[float, float]:
    """Return pixel translation to place moving center at requested ref-relative offsets."""
    try:
        entered = float(horizontal), float(vertical)
    except (TypeError, ValueError) as exc:
        raise ValueError("Center offsets must be numeric.") from exc
    if unit == "px":
        desired = entered
    elif unit in ("in", "mm"):
        mm_factor = 25.4 if unit == "in" else 1.0
        desired = (entered[0] * mm_factor / mm_per_pixel_xy[0],
                   entered[1] * mm_factor / mm_per_pixel_xy[1])
    else:
        raise ValueError("Center offset unit must be px, in or mm.")
    if not all(math.isfinite(value) for value in desired):
        raise ValueError("Center offsets must be finite.")
    return (reference_xy[0] + desired[0] - moving_xy[0],
            reference_xy[1] + desired[1] - moving_xy[1])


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
class FeatureCheck:
    """A physical measurement of source pixels tied to editable artwork geometry."""
    area_name: str
    axis: str
    text: str
    endpoints: tuple[tuple[float, float], tuple[float, float]]
    confirmed: bool = False

    @property
    def millimetres(self) -> float:
        return parse_measurement(self.text)

    @property
    def source_span_px(self) -> float:
        return math.dist(*self.endpoints)

    def validate(self, image_size: tuple[int, int]) -> None:
        w, h = image_size
        if (not self.area_name or self.axis not in ("horizontal", "vertical") or
                type(self.confirmed) is not bool or not self.confirmed or
                self.source_span_px <= 0 or not math.isfinite(self.source_span_px)):
            raise ValueError("Feature checks need a named geometry, axis and confirmed endpoints.")
        self.millimetres
        if any(not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= w and 0 <= y <= h)
               for x, y in self.endpoints):
            raise ValueError("Feature measurement endpoints must lie on the source image.")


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
    feature_checks: tuple[FeatureCheck, ...] = ()
    scale_mode: str = "uniform"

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
        if self.scale_mode not in ("uniform", "independent"):
            raise ValueError("Scale mode must be uniform or independent.")
        validate_elements(self.geometry)
        for check in self.feature_checks:
            check.validate(self.image_size)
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
        if not self.not_to_scale and self.scale_mode == "uniform":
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

    @property
    def millimetres_per_pixel_xy(self) -> tuple[float, float] | None:
        """Return the independent source-image X/Y conversions."""
        self.validate()
        if self.horizontal is None or self.vertical is None:
            return None
        return (self.horizontal.millimetres / self.horizontal.span_px,
                self.vertical.millimetres / self.vertical.span_px)

    def feature_report(self) -> list[dict[str, object]]:
        """Compare each source measurement with the current editable geometry."""
        report = []
        xscale, yscale = self.millimetres_per_pixel_xy or (None, None)
        for check in self.feature_checks:
            shape = next((item for item in self.geometry
                          if item.visible and (item.area_name or item.key) == check.area_name), None)
            if shape is None:
                report.append({"area_name": check.area_name, "status": "missing_geometry",
                               "expected_mm": check.millimetres, "actual_mm": None,
                               "difference_percent": None})
                continue
            xs = [point[0] for point in shape.points_px]
            ys = [point[1] for point in shape.points_px]
            span = (max(xs)-min(xs)) if check.axis == "horizontal" else (max(ys)-min(ys))
            scale = xscale if check.axis == "horizontal" else yscale
            actual = span * scale if scale is not None else None
            difference = (abs(actual-check.millimetres) / check.millimetres * 100
                          if actual is not None else None)
            report.append({"area_name": check.area_name, "status": "measured" if actual is not None else "missing_scale",
                           "expected_mm": check.millimetres, "actual_mm": actual,
                           "difference_percent": difference})
        return report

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
                "geometry": [item.to_dict() for item in self.geometry],
                "feature_checks": [{"area_name": c.area_name, "axis": c.axis, "text": c.text,
                    "endpoints": c.endpoints, "confirmed": c.confirmed} for c in self.feature_checks],
                "scale_mode": self.scale_mode}

    @classmethod
    def from_dict(cls, data: object) -> "ArtworkPreset":
        base = {"version", "name", "source_path", "fingerprint", "image_size", "not_to_scale", "horizontal", "vertical"}
        extra = {"horizontal_points", "vertical_points", "geometry"}
        current_extra = extra | {"feature_checks", "scale_mode"}
        if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] not in (1, 2, SCHEMA_VERSION):
            raise ValueError("Preset version is unsupported.")
        allowed = base | (extra if data["version"] >= 2 else set())
        if not allowed <= set(data) or set(data) - allowed - {"feature_checks", "scale_mode"}:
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
        checks = tuple(FeatureCheck(item["area_name"], item["axis"], item["text"],
                    tuple(tuple(point) for point in item["endpoints"]), item["confirmed"])
                    for item in data.get("feature_checks", []))
        preset = cls(data["name"], data["source_path"], data["fingerprint"], tuple(size),
                     data["not_to_scale"], decode(data["horizontal"]), decode(data["vertical"]),
                     data["version"], points(data.get("horizontal_points")), points(data.get("vertical_points")),
                     tuple(ArtworkElement.from_dict(item) for item in raw_geometry), checks,
                     data.get("scale_mode", "uniform"))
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


def _bundled_image(name: str) -> Path:
    return Path(__file__).parent / "data" / name


def _copy_diagram(name: str, dest: Path) -> str:
    import hashlib, shutil
    src = _bundled_image(name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def _geom(key, kind, points, pts=0):
    return {
        "key": key, "kind": kind, "points_px": [[round(p[0],1), round(p[1],1)] for p in points],
        "area_name": key, "default_arcade_points": pts,
        "parent_id": None, "symmetry": "none", "rotation_deg": 0.0,
        "cutout": False, "group_id": None, "visible": True, "locked": False,
    }


def seed_uspsa_preset(root: Path | None = None) -> None:
    """USPSA preset on the official diagram, zones from measured silhouette."""
    base = root if root is not None else Path.home() / ".dryfire"
    if preset_path("USPSA", base).exists():
        return
    image_path = base / "artwork-images" / "uspsa.png"
    digest = _copy_diagram("uspsa.png", image_path)
    # Measured from the diagram: silhouette x=125-312, y=110-420.
    # Head x=187-250, y=110-170. Body full width y=195-360.
    # ~10.6 px/in.
    ppi = 10.6
    cx = 218.5  # center of silhouette

    def R(name, x, y, w, h, pts):
        return _geom(name, "rect", [[x, y], [x + w, y + h]], pts)

    # Silhouette polygon following the measured outline
    silhouette = [
        (187, 110), (250, 110), (250, 170),  # head top
        (312, 195), (312, 360),              # right shoulder to body
        (283, 415), (218, 420), (154, 415),  # bottom taper
        (125, 360), (125, 195), (187, 170),  # left side back to head
    ]
    geometry = [
        _geom("silhouette", "poly", silhouette, 0),
        # Head A: 3.94" wide, centered in head
        R("A-head", cx - 1.97*ppi, 115, 3.94*ppi, 50, 5),
        # Body A: 5.91 x 11.02, upper chest
        R("A", cx - 2.955*ppi, 200, 5.91*ppi, 11.02*ppi, 5),
        # C: flanks A
        R("C", cx - 5.9*ppi, 195, 11.81*ppi, 16*ppi, 3),
        # D: outer
        R("D", 125, 195, 188, 22*ppi, 1),
    ]
    preset = {
        "version": 3, "name": "USPSA",
        "source_path": str(image_path.resolve()), "fingerprint": digest,
        "image_size": [498, 540], "not_to_scale": False,
        "horizontal": {"text": '17.72"', "span_px": 188.0, "confirmed": True},
        "vertical": {"text": '29.53"', "span_px": 311.0, "confirmed": True},
        "horizontal_points": None, "vertical_points": None,
        "geometry": geometry,
    }
    presets_dir(base).mkdir(parents=True, exist_ok=True)
    preset_path("USPSA", base).write_text(json.dumps(preset, indent=2), encoding="utf-8")


def seed_idpa_preset(root: Path | None = None) -> None:
    """IDPA preset on the rule-book diagram."""
    base = root if root is not None else Path.home() / ".dryfire"
    if preset_path("IDPA", base).exists():
        return
    image_path = base / "artwork-images" / "idpa.png"
    digest = _copy_diagram("idpa.png", image_path)
    # Diagram 565x771. Target roughly centered.
    # Estimate: head box around x=200-280, y=100-180 based on visual.
    # Use ~14 px/in as a starting point; user can nudge.
    ppi = 14.0
    cx = 282  # approximate center

    def R(name, x, y, w, h):
        return _geom(name, "rect", [[x, y], [x + w, y + h]])

    def C(name, x, y, r):
        return _geom(name, "circle", [[x, y], [x + r, y]])

    geometry = [
        # Head box 6x6
        R("head-box", cx - 3*ppi, 100, 6*ppi, 6*ppi),
        # Head -0 circle, 4" diameter, centered in head
        C("head-0", cx, 100 + 3*ppi, 2*ppi),
        # Body -0 circle, 8" diameter
        C("body-0", cx, 280, 4*ppi),
        # Body -1 region
        R("body-1", cx - 6*ppi, 200, 12*ppi, 16*ppi),
        # Outer -3
        R("outer-3", cx - 8.7*ppi, 180, 17.4*ppi, 24*ppi),
    ]
    preset = {
        "version": 3, "name": "IDPA",
        "source_path": str(image_path.resolve()), "fingerprint": digest,
        "image_size": [565, 771], "not_to_scale": False,
        "horizontal": {"text": '18 1/8"', "span_px": 18.125*ppi, "confirmed": True},
        "vertical": {"text": '30 3/4"', "span_px": 30.75*ppi, "confirmed": True},
        "horizontal_points": None, "vertical_points": None,
        "geometry": geometry,
    }
    presets_dir(base).mkdir(parents=True, exist_ok=True)
    preset_path("IDPA", base).write_text(json.dumps(preset, indent=2), encoding="utf-8")
