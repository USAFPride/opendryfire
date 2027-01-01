"""Target geometry and scoring, in real-world inches.

Everything here is defined at **full scale**. Scaling to a printed 1/3 or 1/5
target and converting to simulated distance happens in ``ScaledTarget``, so the
scoring rules are written once and the scale factor cannot be applied twice.

Sources for the numbers:

* USPSA/IPSC Metric target — overall 460 x 760 mm (18.11\" x 29.92\"), A-zone
  150 x 280 mm (5.906\" x 11.024\"). The A-zone is the number that matters: at
  1/5 scale it gives 1.18\" x 2.20\", the size commonly quoted for scaled
  practice targets.
  https://rules.uspsa.org/uspsa/appendix/B1
* NRA B-8 rings (diameters, inches): X 1.695, 10 3.36, 9 5.54, 8 8.00,
  7 11.00, 6 14.80, 5 19.68. The black is the 9-ring outward, i.e. 5.54\".
  https://www.indecorous.com/bullseye/rings.html
* IDPA official target — overall ~18\" x 30\", head box 6\" x 6\". Scoring zones
  from the published diagram (head -0, upper-body circle -0, then -1, then -3).

The A-zone rectangle and the B-8 rings are exact. The USPSA *silhouette outline*
is a documented approximation used only for on-target/off-target calls, never
for scoring — see ``SILHOUETTE_IS_APPROXIMATE``. Measure any printed or 3D
printed target with a ruler before trusting a number from it; a silently
mis-scaled target corrupts every figure downstream and looks entirely normal
while doing so.
"""

from __future__ import annotations

from pathlib import Path

import math
from dataclasses import dataclass, field
from typing import Literal

# The outline is reconstructed from published overall dimensions rather than
# from the rulebook's vector art, so it is good to a few percent at the edges.
SILHOUETTE_IS_APPROXIMATE = True

MM_PER_INCH = 25.4


@dataclass(frozen=True)
class Zone:
    """A scoring region in target-space inches, origin at the A-zone center,
    +x right, +y up."""

    name: str
    points: int
    # Either a rectangle (w, h) centered at (cx, cy), or a circle radius.
    kind: Literal["rect", "circle", "poly"] = "rect"
    cx: float = 0.0
    cy: float = 0.0
    w: float = 0.0
    h: float = 0.0
    r: float = 0.0
    poly: tuple[tuple[float, float], ...] = ()

    def contains(self, x: float, y: float) -> bool:
        if self.kind == "rect":
            return (
                abs(x - self.cx) <= self.w / 2 and abs(y - self.cy) <= self.h / 2
            )
        if self.kind == "circle":
            return math.hypot(x - self.cx, y - self.cy) <= self.r
        return _point_in_poly(x, y, self.poly)


@dataclass(frozen=True)
class TargetSpec:
    """A target at full scale, in inches."""

    key: str
    name: str
    width: float
    height: float
    # Ordered best-first; the first zone that contains the point wins.
    zones: tuple[Zone, ...]
    # The zone that counts as "clean" for pass/fail drills.
    primary_zone: str
    max_points: int = 0
    notes: str = ""

    def score(self, x: float, y: float) -> tuple[str, int]:
        """Score a hit at target-space inches. Returns (zone_name, points)."""
        for z in self.zones:
            if z.contains(x, y):
                return z.name, z.points
        # Off-target is a miss. IDPA scores it as -5.
        if self.key == "idpa":
            return "-5", -5
        return "miss", 0

    def zone(self, name: str) -> Zone:
        for z in self.zones:
            if z.name == name:
                return z
        raise KeyError(f"{self.key} has no zone {name!r}")


# -- USPSA / IPSC Metric ------------------------------------------------------

_A_W, _A_H = 150 / MM_PER_INCH, 280 / MM_PER_INCH  # 5.906" x 11.024" (exact)
_USPSA_W, _USPSA_H = 460 / MM_PER_INCH, 760 / MM_PER_INCH  # 18.11" x 29.92"

# A-zone center sits above the target's mid-height; the body extends further
# down than up. Offsets below place the A-zone so the outline lands correctly.
_A_CENTER_FROM_TOP = 11.6  # inches from the top edge to the A-zone center

# Official USPSA/IPSC metric, inches from the published diagram.
# Overall 17.72 x 29.53. Head box 5.91 wide; head A is 3.94 wide.
# Body A is 5.91 x 11.02. Origin is the center of the bounding box.
_USPSA_W, _USPSA_H = 17.72, 29.53
_USPSA_HEAD_W, _USPSA_HEAD_H = 5.91, 5.91
_USPSA_HEAD_CY = _USPSA_H / 2 - _USPSA_HEAD_H / 2  # head box centered in the top 5.91"
USPSA_METRIC = TargetSpec(
    key="uspsa",
    name="USPSA/IPSC Metric",
    width=_USPSA_W,
    height=_USPSA_H,
    primary_zone="A",
    zones=(
        # Head A (3.94" wide) inside the head box. Checked first.
        Zone("A-head", 5, "rect", 0.0, _USPSA_HEAD_CY, 3.94, 4.0),
        # Rest of the head box.
        Zone("head", 5, "rect", 0.0, _USPSA_HEAD_CY, _USPSA_HEAD_W, _USPSA_HEAD_H),
        # Body A: 5.91 x 11.02, upper chest.
        Zone("A", 5, "rect", 0.0, 2.0, 5.91, 11.02),
        # C flanks the A.
        Zone("C", 3, "rect", 0.0, 0.0, 11.81, 17.72),
        # D is the outer cardboard.
        Zone("D", 1, "rect", 0.0, -1.0, _USPSA_W, 24.0),
    ),
    max_points=5,
    notes="Dimensions from the official USPSA diagram (inches).",
)


# -- IDPA ---------------------------------------------------------------------

# Official IDPA target from the rule book (inches).
# Overall 18 1/8" x 30 3/4", 3/8" border. Head box 6" x 6".
# Head -0 circle is 4" diameter. Body -0 circle is 8" diameter.
# Origin is the center of the overall bounding rectangle.
_IDPA_W, _IDPA_H = 18.125, 30.75
_IDPA_HEAD_W, _IDPA_HEAD_H = 6.0, 6.0
_IDPA_HEAD_CY = _IDPA_H / 2 - _IDPA_HEAD_H / 2  # 12.375
_IDPA_BODY0_R = 4.0
_IDPA_BODY0_CY = 2.0

IDPA = TargetSpec(
    key="idpa",
    name="IDPA Official",
    width=_IDPA_W,
    height=_IDPA_H,
    primary_zone="-0",
    zones=(
        # Head circle is 0. Checked first so it wins over the square.
        Zone("head", 0, "circle", 0.0, _IDPA_HEAD_CY, r=2.0),  # 4" diameter
        # Rest of the head box (outside the circle) is -1.
        Zone("head-1", -1, "rect", 0.0, _IDPA_HEAD_CY, _IDPA_HEAD_W, _IDPA_HEAD_H),
        # Upper-body circle is also -0.
        Zone("-0", 0, "circle", 0.0, _IDPA_BODY0_CY, r=_IDPA_BODY0_R),
        # Broader body -1. Just outside body-0.
        Zone("-1", -1, "rect", 0.0, 0.0, 9.0, 10.0),
        # Outer edges -3. Just inside silhouette.
        Zone("-3", -3, "rect", 0.0, -1.0, 16.0, 22.0),
    ),
    max_points=0,
    notes="Official IDPA dimensions. Zones approximate from published diagram; measure your target.",
)


# -- NRA B-8 ------------------------------------------------------------------

_B8_RINGS: tuple[tuple[str, int, float], ...] = (
    ("X", 10, 1.695),
    ("10", 10, 3.36),
    ("9", 9, 5.54),  # edge of the black
    ("8", 8, 8.00),
    ("7", 7, 11.00),
    ("6", 6, 14.80),
    ("5", 5, 19.68),
)

B8 = TargetSpec(
    key="b8",
    name="NRA B-8",
    width=_B8_RINGS[-1][2],
    height=_B8_RINGS[-1][2],
    primary_zone="9",
    zones=tuple(
        Zone(nm, pts, "circle", 0.0, 0.0, r=dia / 2) for nm, pts, dia in _B8_RINGS
    ),
    max_points=10,
    notes="Black is the 9-ring outward (5.54\" diameter).",
)

# Diameter of the black on a B-8, for "was it in the black" calls.
B8_BLACK_DIAMETER = 5.54

TARGETS: dict[str, TargetSpec] = {t.key: t for t in (USPSA_METRIC, IDPA, B8)}


# -- Scaling ------------------------------------------------------------------


@dataclass(frozen=True)
class ScaledTarget:
    """A physically printed target at some scale, stood at some distance.

    The trick that makes scaled practice work: a 1/5 scale target at 9 ft
    subtends the same angle as a full one at 15 yd, so a group measured here
    converts directly into the group you would shoot at 15 yd.
    ``sim_distance_yd`` is derived, never typed in by hand, so the two can
    never disagree.
    """

    spec: TargetSpec
    scale: float  # 1/3 -> 0.3333, 1/5 -> 0.2
    stand_distance_ft: float

    @property
    def primary_center(self) -> tuple[float, float]:
        zone = self.spec.zone(self.spec.primary_zone)
        return zone.cx, zone.cy

    def printed_to_definition(self, x: float, y: float) -> tuple[float, float]:
        """Convert primary-zone-centered printed inches to full-scale target coordinates."""
        cx, cy = self.primary_center
        return x / self.scale + cx, y / self.scale + cy

    def definition_to_printed(self, x: float, y: float) -> tuple[float, float]:
        """Convert full-scale target coordinates to primary-zone-centered printed inches."""
        cx, cy = self.primary_center
        return (x - cx) * self.scale, (y - cy) * self.scale

    def target_origin_to_printed(self, x: float, y: float) -> tuple[float, float]:
        """Translate printed inches from the target-definition origin to the primary-zone origin."""
        cx, cy = self.primary_center
        return x - cx * self.scale, y - cy * self.scale

    @property
    def sim_distance_yd(self) -> float:
        """Distance this setup simulates, in yards."""
        return (self.stand_distance_ft / 3.0) / self.scale

    @property
    def printed_width(self) -> float:
        return self.spec.width * self.scale

    @property
    def printed_height(self) -> float:
        return self.spec.height * self.scale

    def score(self, x_in: float, y_in: float) -> tuple[str, int]:
        """Score primary-zone-centered *printed-target* inches."""
        return self.spec.score(*self.printed_to_definition(x_in, y_in))

    def to_sim_inches(self, printed_inches: float) -> float:
        """Convert a distance measured on the printed target into the
        equivalent distance at the simulated range."""
        return printed_inches / self.scale

    def describe(self) -> str:
        return (
            f"{self.spec.name} at 1/{round(1 / self.scale)} scale, "
            f"stood at {self.stand_distance_ft:g} ft "
            f"= {self.sim_distance_yd:.0f} yd equivalent "
            f"({self.printed_width:.2f}\" x {self.printed_height:.2f}\" printed)"
        )


# -- Group statistics ---------------------------------------------------------


@dataclass
class GroupStats:
    """Group statistics: size, placement, and shape."""

    n: int
    extreme_spread: float  # inches, printed scale
    sim_extreme_spread: float  # inches at the simulated distance
    centroid: tuple[float, float]
    centroid_offset: float
    mean_radius: float
    shape: str
    in_primary: int = 0

    def summary(self, zone: str = "A") -> str:
        return (
            f"{self.n} shots | group {self.sim_extreme_spread:.2f}\" "
            f"(sim) | {self.in_primary}/{self.n} in {zone} | {self.shape}"
        )


def group_stats(
    hits: list[tuple[float, float]],
    target: ScaledTarget | None = None,
) -> GroupStats:
    """Extreme spread, centroid and shape classification.

    Shape is classified into four buckets — round / low-left / strung vertical
    / off-center — because the fix differs by bucket: low-left is trigger,
    round-but-large is the wobble zone, off-center is a zero problem rather
    than a technique problem.
    """
    n = len(hits)
    if n == 0:
        return GroupStats(0, 0.0, 0.0, (0.0, 0.0), 0.0, 0.0, "no hits")

    xs = [h[0] for h in hits]
    ys = [h[1] for h in hits]
    cx, cy = sum(xs) / n, sum(ys) / n

    spread = 0.0
    for i in range(n):
        for j in range(i + 1, n):
            spread = max(spread, math.hypot(xs[i] - xs[j], ys[i] - ys[j]))

    radii = [math.hypot(x - cx, y - cy) for x, y in hits]
    mean_radius = sum(radii) / n
    offset = math.hypot(cx, cy)

    scale = target.scale if target else 1.0
    return GroupStats(
        n=n,
        extreme_spread=spread,
        sim_extreme_spread=spread / scale,
        centroid=(cx, cy),
        centroid_offset=offset,
        mean_radius=mean_radius,
        shape=classify_shape(hits, (cx, cy), mean_radius),
        in_primary=sum(
            1
            for x, y in hits
            if target and target.score(x, y)[0] == target.spec.primary_zone
        )
        if target
        else 0,
    )


def classify_shape(
    hits: list[tuple[float, float]],
    centroid: tuple[float, float],
    mean_radius: float,
) -> str:
    """Classify a group into four diagnostic buckets.

    Off-center is tested first, because a tight group that is off-centre is a
    sight or zero problem rather than a technique one, and chasing it in dry
    fire is the wrong response.
    """
    n = len(hits)
    if n < 3:
        return "too few shots"

    cx, cy = centroid
    offset = math.hypot(cx, cy)

    # Displaced by more than its own dispersion => systematic, not random.
    if mean_radius > 1e-9 and offset > 1.5 * mean_radius:
        down_left = cx < 0 and cy < 0
        # Low-left specifically is the trigger-jerk signature (right-handed).
        if down_left and abs(cx) > 0.4 * offset and abs(cy) > 0.4 * offset:
            return "low-left (trigger — see Block A)"
        return "off-center (check zero, not technique)"

    # Elongation via the spread of the covariance ellipse.
    vx = sum((x - cx) ** 2 for x, _ in hits) / n
    vy = sum((y - cy) ** 2 for _, y in hits) / n
    vxy = sum((x - cx) * (y - cy) for x, y in hits) / n
    tr, det = vx + vy, vx * vy - vxy * vxy
    disc = max(tr * tr / 4 - det, 0.0)
    lam1 = tr / 2 + math.sqrt(disc)
    lam2 = max(tr / 2 - math.sqrt(disc), 1e-12)
    elongation = math.sqrt(lam1 / lam2)

    if elongation > 2.0:
        vertical = vy > vx
        return "strung vertical" if vertical else "strung horizontal"
    return "round"


def _point_in_poly(x: float, y: float, poly: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xint = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < xint:
                inside = not inside
    return inside


def from_artwork(name: str, root: Path | None = None) -> TargetSpec | None:
    """Build a scoring target from a saved artwork preset, if one exists.

    Pixel shapes are converted to target-space inches using the preset's
    dimension spans. Origin is the center of the reference image, +y up.
    """
    from . import artwork
    try:
        preset = artwork.load_preset(name, root)
    except (OSError, ValueError):
        return None
    if not preset.geometry or preset.horizontal is None or preset.vertical is None:
        return None
    ppx = preset.horizontal.span_px / preset.horizontal.millimetres * 25.4
    ppy = preset.vertical.span_px / preset.vertical.millimetres * 25.4
    if ppx <= 0 or ppy <= 0:
        return None
    img_w, img_h = preset.image_size
    cx_px, cy_px = img_w / 2, img_h / 2

    def to_in(px, py):
        return (px - cx_px) / ppx, (cy_px - py) / ppy

    zones = []
    for shape in preset.geometry:
        if not shape.visible or shape.area_name.lower() in ("silhouette",):
            continue
        pts = [to_in(x, y) for x, y in shape.points_px]
        name = shape.area_name or shape.key
        pts_val = shape.default_arcade_points
        if shape.kind == "circle" and len(pts) == 2:
            (cx, cy), (ex, ey) = pts
            zones.append(Zone(name, pts_val, "circle", cx, cy, r=math.hypot(ex - cx, ey - cy)))
        elif shape.kind == "rect" and len(pts) == 2:
            (x1, y1), (x2, y2) = pts
            zones.append(Zone(name, pts_val, "rect", (x1 + x2) / 2, (y1 + y2) / 2,
                              w=abs(x2 - x1), h=abs(y2 - y1)))
        elif len(pts) >= 3:
            zones.append(Zone(name, pts_val, "poly", poly=tuple(pts)))
    if not zones:
        return None
    def area(z):
        if z.kind == "circle":
            return 3.14 * z.r * z.r
        if z.kind == "rect":
            return z.w * z.h
        if z.poly:
            xs = [p[0] for p in z.poly]
            ys = [p[1] for p in z.poly]
            return (max(xs) - min(xs)) * (max(ys) - min(ys))
        return 1e9
    zones.sort(key=area)
    return TargetSpec(
        key=name.lower(), name=preset.name,
        width=preset.horizontal.millimetres / 25.4,
        height=preset.vertical.millimetres / 25.4,
        primary_zone=zones[0].name, zones=tuple(zones), max_points=5,
    )
