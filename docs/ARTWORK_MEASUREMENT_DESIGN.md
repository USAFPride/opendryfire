# Target Library artwork measurement design

## Purpose and scope

Imported reference artwork may be approximate, stretched, cropped, or explicitly
not to scale. A dimension measurement must therefore describe the relationship
between selected image points and a real physical length; it must not certify
the rest of the drawing. This document defines a future measurement contract
and a low-friction validation workflow. It does not change current preset data
or behavior.

Artwork measurement establishes physical dimensions for shapes drawn in an
image. Camera-plane calibration establishes the mapping from camera pixels to
the physical target plane. These are separate operations and separate sources
of evidence. Artwork dimensions must not be inferred from camera perspective,
and camera calibration must not silently repair artwork geometry.

## Measurement coordinate contract

Each measurement is a named record containing two source-image endpoints
`(x1, y1)` and `(x2, y2)`, an entered physical length with explicit units, an
axis (`horizontal`, `vertical`, or a future arbitrary direction), and a
confirmation state. Source-image coordinates refer to the decoded image before
any preview zoom, pan, or widget scaling. The measured pixel span is the
Euclidean distance between the endpoints. The physical length applies to the
feature bounded by those endpoints, not to the full image or an assumed drawing
scale.

For a horizontal measurement, the record gives `sx = physical_length / pixel_dx`
and should be nearly horizontal. For a vertical measurement it gives
`sy = physical_length / pixel_dy` and should be nearly vertical. If endpoints
are materially diagonal, report the actual direction and use a two-dimensional
model rather than silently treating its length as an axis span.

The normalized target coordinate system uses a documented target origin, +x
right and +y up. Under independent axis scaling, an image point maps as
`X = (x - x0) * sx` and `Y = (y0 - y) * sy`, after conversion to the selected
physical unit. The origin `(x0, y0)` is an explicit image-space anchor, normally
the image center or a user-selected target datum. It is not inferred from the
scoring primary zone. Every artwork shape uses this same mapping unless a
separately reviewed local correction is explicitly supported.

Independent axis scaling is intentional: it can place selected horizontal and
vertical dimensions at their entered physical lengths even when the source
image has been stretched. It does not make other features accurate, undo
perspective, or validate zone geometry. A preset should disclose whether it is
uniformly scaled or independently scaled so comparisons and overlays remain
understandable.

## Optional feature measurements

Users may add named known features after the base width and height, such as a
head-box width/height, circle diameter, spacing between scoring-zone centers,
or a known target border. A feature measurement records endpoints, physical
length, feature name, and expected direction. These measurements are validation
evidence by default; they do not silently override the base x/y mapping.

If a feature is materially inconsistent, the UI identifies the exact feature
and reports the image span, entered physical size, predicted size under the
current mapping, and discrepancy. The user can correct its endpoints or value,
mark the drawing as not to scale, or continue with a clearly acknowledged
approximation. A future locally corrected geometry mode would need explicit
per-feature transforms, provenance, and its own review; it is outside this
initial contract.

## Discrepancy reporting and tolerances

The UI should report measurements as numbers, not only as pass/fail. Show
horizontal and vertical scale in physical units per pixel, their relative
difference, the selected endpoint coordinates, and each optional feature's
predicted-versus-entered dimension. Highlight endpoints on the artwork and
preview the resulting normalized target before saving.

Proposed initial tolerances:

- Endpoint direction: horizontal/vertical lines within 5 degrees of the named
  axis. Outside that range, ask the user to correct the endpoints or use an
  arbitrary-direction measurement.
- Base axis consistency: when the user selects **uniform scale**, require x/y
  scale difference no greater than 2%. Above 2%, show the measured difference
  and require correction or explicit independent-axis mode.
- Feature checks: warn at more than 2% dimension error; require explicit
  acknowledgement above 5%. These are review thresholds, not claims of
  physical accuracy. Revisit them against real printed targets before making
  them scoring gates.
- Measurement repeatability: when requested, allow a second independent
  endpoint selection and report the difference; do not silently average
  substantially different picks.

No tolerance can detect a wrong but plausible entered dimension without
independent physical evidence. Confirmed values are user measurements, not
machine-verified facts.

## User correction workflow

1. Import the image as **not to scale** by default. Show the source image and
   explain that artwork may not preserve dimensions.
2. Select a known horizontal feature, enter its physical length, and review the
   highlighted endpoints and measured pixel span.
3. Repeat for a known vertical feature. Present uniform scale if the axis rates
   agree within tolerance; otherwise explain the mismatch and offer explicit
   independent-axis scaling.
4. Optionally check a known scoring feature or center spacing. Show its
   predicted size and discrepancy without changing geometry automatically.
5. Preview the converted zones and origin. Let the user nudge or redraw
   geometry on the source image and inspect the resulting physical dimensions.
6. Save only after confirmation. Preserve original source bytes and existing
   artwork elements; editing creates a reviewed preset revision.

Setup should remain usable with just one or two known measurements. Optional
checks improve confidence but should not force users through a long survey.
Unmeasured geometry remains visibly unverified rather than being labeled
accurate.

## Camera-plane calibration boundary

Camera calibration maps camera pixels to coordinates on the target plane using
coplanar physical points. It must use the delivered camera image dimensions and
the selected target's physical calibration points. Perspective correction
belongs in this mapping. Its reprojection residual describes fit quality for
those calibration points; it does not certify the imported artwork between
them.

Artwork normalization maps source-artwork pixels to physical target
coordinates. It can use independent x/y scales for a stretched scan. It cannot
remove projective distortion from a photograph. A photographed reference must
first be rectified from known coplanar points or treated as approximate. Do not
reuse the artwork scale as camera calibration, or combine the two mappings
without a documented coordinate transform.

## Backward compatibility and preset preservation

Existing version 1–3 presets remain readable with their current fields and
interpretation. Existing `horizontal`, `vertical`, `span_px`, endpoint fields,
and `not_to_scale` values must not be rewritten or automatically migrated.
New records should be additive and versioned; old presets without endpoint
records remain valid, with endpoint lines offered for review when opened.

Opening a preset must never rewrite its source image or geometry. Corrections
are saved only after user confirmation, preferably as an explicit revision or
using the existing overwrite confirmation. Presets with incomplete or
conflicting measurements remain available for viewing and editing; scoring
must surface the chosen scale mode and any unverified dimensions.

## Known physical IDPA artwork discrepancy

The customized physical-acceptance IDPA preset has confirmed overall spans of
18 1/8 in across 253.75 px and 30 3/4 in across 430.5 px, both implying 14
px/in. Its visible outer polygon spans 330.34 px horizontally and 439.46 px
vertically, or about 23.60 by 31.39 in under those measurements. Its head-box
rectangle is about 109.08 by 109.18 px (7.79 by 7.80 in), and the stored
head-0/body-0 center separation is about 183.55 px (13.11 in).

This is an artwork geometry and measurement validation limitation: the
confirmed overall dimensions do not agree with the visible outer and head-box
geometry. It is distinct from the corrected fifth-click coordinate-origin
defect. The preset must remain unchanged absent user correction; do not
automatically migrate or reshape it. Future Target Library validation should
show these discrepancies and let the user review or correct the artwork.
