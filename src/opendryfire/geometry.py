"""Mapping camera pixels to target-plane inches.

A homography maps one *plane* to another, so every reference point used to build
it must lie in the same physical plane as the scoring surface. This is the one
place where a plausible-looking setup silently produces wrong numbers:

    Markers on the table, target standing vertically  -> WRONG
    Markers on a backer board behind the target       -> wrong by the parallax
                                                         of the offset
    Points on the target's own face                   -> correct

With the camera ~1m away and 20 degrees off-axis, a marker plane sitting 20mm
behind the target face displaces a hit by roughly 7mm — about 0.3\", which is a
quarter of a 1/5-scale A-zone. That is invisible in the output and would corrupt
a whole phase of training, so the default reference is the target's *own*
engraved A-zone, which cannot be out of plane with itself.

ArUco remains available for flat setups (a paper target taped to a wall with
markers printed on the same sheet), where coplanarity is automatic.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .targets import ScaledTarget, TARGETS

ARUCO_DICT = cv2.aruco.DICT_4X4_50
# Marker ids, in the order top-left, top-right, bottom-right, bottom-left.
ARUCO_IDS = (0, 1, 2, 3)

# Half width/height of each target at full scale, in inches — used to size the
# scoring mask. USPSA Metric is 460 x 760 mm; the B-8's outermost 5-ring is
# 19.68\" across. IDPA is 18\" x 30\".
TARGET_HALF_EXTENTS: dict[str, tuple[float, float]] = {
    "uspsa": (9.06, 14.96),
    "idpa": (9.0, 15.0),
    "b8": (9.84, 9.84),
}


@dataclass
class TargetFrame:
    """A calibrated mapping from image pixels to printed-target inches.

    Target-space origin is the A-zone centre, +x right, +y **up** (image y runs
    down, so the homography flips it). Units are inches on the *printed* target;
    convert to simulated-distance inches with ``ScaledTarget.to_sim_inches``.
    """

    homography: np.ndarray  # 3x3, image px -> target inches
    reference: str  # what was clicked/detected, for the record
    image_size: tuple[int, int]
    origin_offset: tuple[float, float] = (0.0, 0.0)
    target_key: str = ""
    scale: float = 1.0
    stand_distance_ft: float = 0.0
    # Points used to build it, kept so a calibration can be audited or redrawn.
    image_points: tuple[tuple[float, float], ...] = ()
    target_points: tuple[tuple[float, float], ...] = ()
    drift_signature: list[float] = field(default_factory=list)
    coordinate_frame: str = "primary-zone-centered-v1"

    @property
    def inverse(self) -> np.ndarray:
        return np.linalg.inv(self.homography)

    def to_target(self, px: float, py: float) -> tuple[float, float]:
        """Image pixel -> printed-target inches."""
        if self.coordinate_frame == "unverified-legacy":
            raise ValueError("Calibration coordinate frame is ambiguous; recalibrate the target before scoring.")
        v = self.homography @ np.array([px, py, 1.0])
        x, y = float(v[0] / v[2]), float(v[1] / v[2])
        ox, oy = getattr(self, "origin_offset", (0.0, 0.0))
        x, y = x - ox, y - oy
        if self.coordinate_frame == "target-origin-printed-v1":
            spec = TARGETS.get(self.target_key)
            if spec is None:
                raise ValueError("Calibration target is unknown; recalibrate before scoring.")
            return ScaledTarget(spec, self.scale, self.stand_distance_ft).target_origin_to_printed(x, y)
        return x, y

    def to_image(self, x: float, y: float) -> tuple[float, float]:
        """Printed-target inches -> image pixel."""
        if self.coordinate_frame == "unverified-legacy":
            raise ValueError("Calibration coordinate frame is ambiguous; recalibrate the target before scoring.")
        if self.coordinate_frame == "target-origin-printed-v1":
            spec = TARGETS.get(self.target_key)
            if spec is None:
                raise ValueError("Calibration target is unknown; recalibrate before scoring.")
            cx, cy = ScaledTarget(spec, self.scale, self.stand_distance_ft).primary_center
            x, y = x + cx*self.scale, y + cy*self.scale
        ox, oy = getattr(self, "origin_offset", (0.0, 0.0))
        x, y = x + ox, y + oy
        v = self.inverse @ np.array([x, y, 1.0])
        return float(v[0] / v[2]), float(v[1] / v[2])

    def reprojection_error(self) -> float:
        """RMS error, in inches, of the calibration points through the fit.

        With exactly 4 points the homography is exact and this is ~0; it only
        becomes meaningful with 5+ points. Reported so a bad fit is visible.
        """
        if len(self.image_points) < 4:
            return 0.0
        errs = []
        for (px, py), (tx, ty) in zip(self.image_points, self.target_points):
            mx, my = self.to_target(px, py)
            if self.coordinate_frame == "target-origin-printed-v1":
                spec = TARGETS.get(self.target_key)
                if spec is None:
                    raise ValueError("Calibration target is unknown; recalibrate before scoring.")
                tx, ty = ScaledTarget(spec, self.scale, self.stand_distance_ft).target_origin_to_printed(tx, ty)
            errs.append(np.hypot(mx - tx, my - ty))
        return float(np.sqrt(np.mean(np.square(errs))))

    def scoring_mask(
        self, shape: tuple[int, int], margin_frac: float = 0.25
    ) -> np.ndarray:
        """A mask covering the target plus a proportional margin, in image space.

        This is what removes the room from the problem. The background is warm
        cherry wood and a bamboo table, both red-dominant; masking to the target
        plane means they are never examined at all.

        The margin is a *fraction* of the target, not a fixed number of inches.
        An absolute margin cannot work across scales: two inches around a 1/3
        target is a sensible border, while the same two inches around a 3.6\"
        wide 1/5 target more than doubles it and pulls the wall back into frame.

        The margin exists so a shot that just misses is still recorded — the
        plan asks \"all 5 in the A-zone? Y/N\", and a near miss is a different
        datum from no detection at all.
        """
        h, w = shape[:2]
        spec = TARGET_HALF_EXTENTS.get(self.target_key, (9.06, 14.96))
        half_w = spec[0] * self.scale * (1 + margin_frac)
        half_h = spec[1] * self.scale * (1 + margin_frac)
        definition_corners = [(-half_w / self.scale, half_h / self.scale),
                              (half_w / self.scale, half_h / self.scale),
                              (half_w / self.scale, -half_h / self.scale),
                              (-half_w / self.scale, -half_h / self.scale)]
        target = TARGETS.get(self.target_key)
        corners = ([(x, y) for x, y in definition_corners] if target is None else
                   [ScaledTarget(target, self.scale, self.stand_distance_ft).definition_to_printed(x, y)
                    for x, y in definition_corners])
        pts = np.array([self.to_image(x, y) for x, y in corners], dtype=np.int32)
        mask = np.zeros((h, w), dtype=np.uint8)
        cv2.fillConvexPoly(mask, pts, 255)
        return mask

    # -- persistence ----------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "homography": self.homography.tolist(),
            "reference": self.reference,
            "image_size": list(self.image_size),
            "origin_offset": list(getattr(self, "origin_offset", (0.0, 0.0))),
            "target_key": self.target_key,
            "scale": self.scale,
            "stand_distance_ft": self.stand_distance_ft,
            "image_points": [list(p) for p in self.image_points],
            "target_points": [list(p) for p in self.target_points],
            "drift_signature": self.drift_signature,
            "schema_version": 2,
            "coordinate_frame": self.coordinate_frame,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TargetFrame":
        if not isinstance(d, dict):
            raise ValueError("calibration must be a JSON object; run dryfire calibrate again")
        try:
            h = np.asarray(d["homography"], dtype=np.float64)
            size = tuple(d.get("image_size", (0, 0)))
            scale = float(d.get("scale", 1.0))
            distance = float(d.get("stand_distance_ft", 0.0))
            raw_offset = d.get("origin_offset", (0.0, 0.0))
            if (not isinstance(raw_offset, (list, tuple)) or len(raw_offset) != 2
                    or not all(np.isfinite(float(v)) for v in raw_offset)):
                raise ValueError("origin_offset must contain two finite coordinates")
            if h.shape != (3, 3) or not np.all(np.isfinite(h)):
                raise ValueError("homography must be a finite 3x3 matrix")
            if len(size) != 2 or any(type(v) is not int or v < 0 for v in size):
                raise ValueError("image_size must contain two non-negative integers")
            if not np.isfinite(scale) or scale <= 0 or not np.isfinite(distance) or distance < 0:
                raise ValueError("scale and stand distance must be finite and in range")
            points = []
            for key in ("image_points", "target_points"):
                raw = d.get(key, ())
                arr = np.asarray(raw, dtype=np.float64)
                if arr.size and (arr.ndim != 2 or arr.shape[1] != 2 or not np.all(np.isfinite(arr))):
                    raise ValueError(f"{key} must contain finite coordinate pairs")
                points.append(tuple(tuple(float(x) for x in p) for p in arr.reshape(-1, 2)))
            signature = np.asarray(d.get("drift_signature", []), dtype=np.float64)
            if signature.ndim != 1 or signature.size > 4096 or not np.all(np.isfinite(signature)):
                raise ValueError("drift_signature must be a finite one-dimensional array")
            reference = str(d.get("reference", ""))
            coordinate_frame = d.get("coordinate_frame")
            if "schema_version" in d:
                if d["schema_version"] != 2 or coordinate_frame not in (
                    "primary-zone-centered-v1", "target-origin-printed-v1"
                ):
                    raise ValueError("unsupported calibration coordinate schema; recalibrate the target")
            else:
                coordinate_frame = _identify_legacy_frame(
                    reference, str(d.get("target_key", "")), scale, points[1]
                )
            return cls(
                homography=h,
                reference=reference,
                image_size=size,
                origin_offset=tuple(float(v) for v in raw_offset),
                target_key=str(d.get("target_key", "")),
                scale=scale,
                stand_distance_ft=distance,
                image_points=points[0],
                target_points=points[1],
                drift_signature=signature.tolist(),
                coordinate_frame=coordinate_frame,
            )
        except (KeyError, TypeError, OverflowError) as exc:
            raise ValueError("invalid calibration data; run dryfire calibrate again") from exc

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "TargetFrame":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


def frame_size_problem(
    tf: TargetFrame, size: tuple[int, int]
) -> str | None:
    """Why frames of ``size`` cannot be scored through ``tf``, or None.

    A calibration maps *these* pixels to inches, so it is valid only for the
    frame geometry it was built in. The camera does not reliably deliver the
    format it was asked for and its own property read-back does not reveal that
    (see ``camera.Camera._configure``), so the check has to be made against
    real frames, here, before anything is scored.

    The two formats are not the same view at two sizes. Measured on the
    reference hardware, the 16:9 stream is the 4:3 one scaled 0.9 with ~120
    rows cut from the top and bottom; scoring 16:9 pixels through a 4:3
    calibration moved the A-zone centre by 0.90\", on a zone 1.18\" wide. That is
    a whole-zone error which looks like an ordinary high-left group, which is
    why this refuses instead of warning.
    """
    have, want = tuple(size), tuple(tf.image_size)
    if 0 in have or 0 in want or have == want:
        return None
    return (
        f"this calibration was built on {want[0]}x{want[1]} frames but the "
        f"camera is delivering {have[0]}x{have[1]}. Those are different views, "
        f"not one view at two sizes, so every hit would be scored through the "
        f"wrong geometry.\n"
        f"  Fix the format (`dryfire probe` shows what each camera grants), or "
        f"recalibrate at this size with `dryfire calibrate`."
    )


def calibration_format_problem(
    requested: tuple[int, int], delivered: tuple[int, int]
) -> str | None:
    """Why a calibration must not be *built* on ``delivered``, or None.

    §16 stopped the wrong format being scored through; it did not stop one
    being written down. A calibrate run that silently lands in the device's
    default format saves a valid-looking `TargetFrame` whose ``image_size`` is
    a view the shooter never asked for, and the reprojection error is perfect
    because the corners really were clicked in it. The evidence that anything
    is wrong exists only at that moment — every later command sees a good file
    and a stream that disagrees with it, and blames the stream.

    So the refusal belongs here, before the corners are clicked: a format the
    driver did not grant is not a format to record geometry in. Asking for the
    delivered size explicitly is the escape hatch, exactly as a bare
    ``--camera 1`` is for the name-to-index check.
    """
    want, have = tuple(requested), tuple(delivered)
    if 0 in want or 0 in have or want == have:
        return None
    return (
        f"refusing to calibrate on a {have[0]}x{have[1]} stream: "
        f"{want[0]}x{want[1]} was asked for and the camera granted something "
        f"else. Those are different views, not one view at two sizes, so a "
        f"calibration built here would record geometry for a format you did "
        f"not choose — and every later run would either be refused for not "
        f"matching it, or scored through it.\n"
        f"  Format negotiation loses this on roughly one open in eight "
        f"(DESIGN.md 16), so simply running `dryfire calibrate` again usually "
        f"takes it.\n"
        f"  If {have[0]}x{have[1]} is the format you actually want, ask for it:"
        f"  --width {have[0]} --height {have[1]}"
    )


def build_homography(
    image_points: list[tuple[float, float]],
    target_points: list[tuple[float, float]],
    max_residual_in: float = 0.05,
) -> np.ndarray:
    """Least-squares homography from image pixels to target inches.

    ``cv2.findHomography`` does not reliably return None for degenerate input —
    give it four collinear points and it hands back a matrix that maps none of
    them correctly. Since a bad calibration produces plausible-looking but wrong
    inches forever after, the fit is verified here by reprojecting the very
    points it was built from and rejecting it if they do not land.
    """
    if len(image_points) < 4:
        raise ValueError("need at least 4 point correspondences")
    src = np.array(image_points, dtype=np.float64)
    dst = np.array(target_points, dtype=np.float64)

    if _quad_area(src) < 1e-6 or _quad_area(dst) < 1e-9:
        raise ValueError(
            "calibration points are collinear or coincident — click the four "
            "A-zone corners in order (top-left, top-right, bottom-right, "
            "bottom-left), not along one edge"
        )

    H, _ = cv2.findHomography(src, dst, method=0)
    if H is None or not np.all(np.isfinite(H)):
        raise RuntimeError("homography fit failed; re-run calibration")

    projected = cv2.perspectiveTransform(src.reshape(-1, 1, 2), H).reshape(-1, 2)
    residual = float(np.sqrt(np.mean(np.sum((projected - dst) ** 2, axis=1))))
    if residual > max_residual_in:
        raise RuntimeError(
            f"homography does not fit its own calibration points "
            f"(residual {residual:.3f}\" > {max_residual_in}\"). The points are "
            f"probably degenerate or clicked out of order."
        )
    return H


def _quad_area(pts: np.ndarray) -> float:
    """Shoelace area of the polygon through the points, as a degeneracy test.
    Collinear or coincident points enclose no area."""
    x, y = pts[:, 0], pts[:, 1]
    return float(abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2.0)


def azone_reference_points(target: ScaledTarget) -> list[tuple[float, float]]:
    """The four A-zone corners in printed-target inches, clockwise from
    top-left. This is the default calibration reference because it is engraved
    into the target's own face and so is exactly coplanar with the scoring
    surface."""
    z = target.spec.zone(target.spec.primary_zone)
    if z.kind == "circle":
        r = z.r * target.scale
        return [(-r, r), (r, r), (r, -r), (-r, -r)]
    hw = (z.w / 2) * target.scale
    hh = (z.h / 2) * target.scale
    return [(-hw, hh), (hw, hh), (hw, -hh), (-hw, -hh)]


def _definition_outer_corners(target: ScaledTarget) -> list[tuple[float, float]]:
    hw, hh = target.spec.width / 2, target.spec.height / 2
    return [(-hw, hh), (hw, hh), (hw, -hh), (-hw, -hh)]


def _legacy_head_box_corners(target: ScaledTarget) -> list[tuple[float, float]]:
    head = next((z for name in ("head-1", "head", "head-box", "A-head")
                 for z in target.spec.zones if z.name == name), None)
    if head is None:
        return _definition_outer_corners(target)
    return [(head.cx-head.w/2, head.cy+head.h/2),
            (head.cx+head.w/2, head.cy+head.h/2),
            (head.cx+head.w/2, head.cy-head.h/2),
            (head.cx-head.w/2, head.cy-head.h/2)]


def _identify_legacy_frame(reference: str, target_key: str, scale: float,
                           target_points: tuple[tuple[float, float], ...]) -> str:
    spec = TARGETS.get(target_key)
    if spec is None or len(target_points) != 4:
        return "unverified-legacy"
    target = ScaledTarget(spec, scale, 0.0)
    evidence = {
        "a-zone corners": ("primary-zone-centered-v1", azone_reference_points(target)),
        "outer corners": ("target-origin-printed-v1", [(x*scale, y*scale) for x, y in _definition_outer_corners(target)]),
        "head box corners": ("target-origin-printed-v1", [(x*scale, y*scale) for x, y in _legacy_head_box_corners(target)]),
    }.get(reference)
    # The former IDPA outer-corner GUI applied an unsaved fifth-click origin
    # offset. Its four saved points cannot prove that offset, so refuse scoring.
    if target_key == "idpa" and reference == "outer corners":
        return "unverified-legacy"
    if evidence is None:
        return "unverified-legacy"
    frame, expected = evidence
    if np.allclose(np.asarray(target_points), np.asarray(expected), rtol=0, atol=1e-6):
        return frame
    return "unverified-legacy"


def outer_corners(target: ScaledTarget) -> list[tuple[float, float]]:
    """Four corners of the full target bounding rectangle, clockwise from
    top-left, in printed-target inches. Use this for silhouette targets
    (IDPA, USPSA) when the user clicks the outer cardboard edges."""
    return [target.definition_to_printed(x, y) for x, y in _definition_outer_corners(target)]


def head_box_corners(target: ScaledTarget) -> list[tuple[float, float]]:
    """Four corners of the head box, clockwise from top-left, in printed inches.

    The IDPA head is a true rectangle. Using it as the lock reference avoids
    the distortion that comes from mapping the angled outer silhouette onto a
    rectangle.
    """
    head = None
    for name in ("head-1", "head", "head-box", "A-head"):
        for z in target.spec.zones:
            if z.name == name:
                head = z
                break
        if head is not None:
            break
    if head is None:
        return outer_corners(target)
    if head.kind == "poly" and head.poly:
        xs = [p[0] for p in head.poly]
        ys = [p[1] for p in head.poly]
        cx = (min(xs) + max(xs)) / 2 * target.scale
        cy = (min(ys) + max(ys)) / 2 * target.scale
        w = (max(xs) - min(xs)) * target.scale
        h = (max(ys) - min(ys)) * target.scale
    else:
        cx, cy = head.cx * target.scale, head.cy * target.scale
        w, h = head.w * target.scale, head.h * target.scale
    hw, hh = (head.w / 2) * target.scale, (head.h / 2) * target.scale
    return [target.definition_to_printed(x / target.scale, y / target.scale)
            for x, y in [(cx-hw, cy+hh), (cx+hw, cy+hh),
                         (cx+hw, cy-hh), (cx-hw, cy-hh)]]


def calibrate_from_points(
    image_points: list[tuple[float, float]],
    target: ScaledTarget,
    image_size: tuple[int, int],
    reference: str = "a-zone corners",
) -> TargetFrame:
    """Build a TargetFrame from four clicked A-zone corners."""
    tgt = azone_reference_points(target)
    if len(image_points) != len(tgt):
        raise ValueError(f"expected {len(tgt)} points, got {len(image_points)}")
    H = build_homography(image_points, tgt)
    return TargetFrame(
        homography=H,
        reference=reference,
        image_size=image_size,
        target_key=target.spec.key,
        scale=target.scale,
        stand_distance_ft=target.stand_distance_ft,
        image_points=tuple(image_points),
        target_points=tuple(tgt),
    )


def calibrate_from_outer_corners(
    image_points: list[tuple[float, float]],
    target: ScaledTarget,
    image_size: tuple[int, int],
    reference: str = "outer corners",
) -> TargetFrame:
    """Build a TargetFrame from four clicked outer corners of the full target.

    Use this for IDPA and other silhouette targets where the user clicks the
    extreme corners of the cardboard, not a small inner zone.
    """
    tgt = outer_corners(target)
    if len(image_points) != len(tgt):
        raise ValueError(f"expected {len(tgt)} points, got {len(image_points)}")
    H = build_homography(image_points, tgt)
    return TargetFrame(
        homography=H,
        reference=reference,
        image_size=image_size,
        target_key=target.spec.key,
        scale=target.scale,
        stand_distance_ft=target.stand_distance_ft,
        image_points=tuple(image_points),
        target_points=tuple(tgt),
    )


# -- ArUco path ---------------------------------------------------------------


def detect_aruco(frame: np.ndarray) -> dict[int, np.ndarray]:
    """Return {marker_id: 4x2 corner array} for every marker found."""
    detector = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(ARUCO_DICT),
        cv2.aruco.DetectorParameters(),
    )
    corners, ids, _ = detector.detectMarkers(frame)
    if ids is None:
        return {}
    return {int(i): c.reshape(4, 2) for i, c in zip(ids.ravel(), corners)}



def calibrate_from_head_box(
    image_points: list[tuple[float, float]],
    target: ScaledTarget,
    image_size: tuple[int, int],
    reference: str = "head box corners",
) -> TargetFrame:
    """Build a TargetFrame from the four corners of the head box.

    Preferred for IDPA: the head is a true rectangle, so the homography does
    not have to force angled outer corners into a rectangle.
    """
    tgt = head_box_corners(target)
    if len(image_points) != len(tgt):
        raise ValueError(f"expected {len(tgt)} points, got {len(image_points)}")
    H = build_homography(image_points, tgt)
    return TargetFrame(
        homography=H,
        reference=reference,
        image_size=image_size,
        target_key=target.spec.key,
        scale=target.scale,
        stand_distance_ft=target.stand_distance_ft,
        image_points=tuple(image_points),
        target_points=tuple(tgt),
    )


def calibrate_from_aruco(
    frame: np.ndarray,
    marker_positions: dict[int, tuple[float, float]],
) -> TargetFrame | None:
    """Build a TargetFrame from markers whose centres are at known target-space
    inches. Requires all four; a partial detection returns None rather than a
    degraded fit."""
    found = detect_aruco(frame)
    have = [i for i in marker_positions if i in found]
    if len(have) < 4:
        return None
    img_pts = [tuple(found[i].mean(axis=0)) for i in have]
    tgt_pts = [marker_positions[i] for i in have]
    H = build_homography(img_pts, tgt_pts)  # type: ignore[arg-type]
    return TargetFrame(
        homography=H,
        reference=f"aruco {sorted(have)}",
        image_size=(frame.shape[1], frame.shape[0]),
        image_points=tuple(img_pts),  # type: ignore[arg-type]
        target_points=tuple(tgt_pts),
    )


def make_marker_sheet(
    out_path: Path,
    target: ScaledTarget,
    marker_in: float = 1.0,
    dpi: int = 300,
) -> dict[int, tuple[float, float]]:
    """Render a printable sheet of four ArUco markers around the target area.

    Only correct for *flat* setups — a paper target on the same sheet, taped to
    a wall. Do not use it with a standing 3D printed target: the markers would
    sit in a different plane from the target face. See the module docstring.
    """
    half_w = target.printed_width / 2 + marker_in
    half_h = target.printed_height / 2 + marker_in
    positions = {
        ARUCO_IDS[0]: (-half_w, half_h),
        ARUCO_IDS[1]: (half_w, half_h),
        ARUCO_IDS[2]: (half_w, -half_h),
        ARUCO_IDS[3]: (-half_w, -half_h),
    }
    sheet_w = int((2 * half_w + marker_in * 2) * dpi)
    sheet_h = int((2 * half_h + marker_in * 2) * dpi)
    sheet = np.full((sheet_h, sheet_w, 3), 255, dtype=np.uint8)
    dic = cv2.aruco.getPredefinedDictionary(ARUCO_DICT)
    px = int(marker_in * dpi)

    for mid, (x, y) in positions.items():
        img = cv2.aruco.generateImageMarker(dic, mid, px)
        cx = int((x + half_w + marker_in) * dpi)
        cy = int((half_h + marker_in - y) * dpi)
        x0, y0 = cx - px // 2, cy - px // 2
        sheet[y0 : y0 + px, x0 : x0 + px] = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), sheet)
    return positions


# -- drift detection ----------------------------------------------------------


def signature(frame: np.ndarray, mask: np.ndarray | None = None) -> list[float]:
    """A cheap descriptor of the scene, used to notice the tripod being bumped.

    A downsampled grayscale grid; comparing it frame to frame catches a shifted
    camera without needing feature matching.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if mask is not None:
        gray = cv2.bitwise_and(gray, gray, mask=mask)
    small = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
    return (small.astype(np.float64) / 255.0).ravel().tolist()


def drift_score(a: list[float], b: list[float]) -> float:
    """RMS difference between two signatures. Empirically, >0.06 means the
    camera or the target moved enough to invalidate the calibration."""
    if not a or not b or len(a) != len(b):
        return 0.0
    va, vb = np.array(a), np.array(b)
    return float(np.sqrt(np.mean((va - vb) ** 2)))


DRIFT_THRESHOLD = 0.06
