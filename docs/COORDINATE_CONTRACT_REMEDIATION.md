# Target coordinate contract remediation design

Status: proposal for review. This document proposes behavior and migration;
it makes no application or test changes.

## IDPA behavioral reference (supersedes earlier IDPA wording below)

IDPA is the most extensively developed and closest-to-correct target in this
application. It is the primary behavioral reference for the shared coordinate
contract, not merely a compatibility case. Preserve its current lock, scoring,
artwork and overlay behavior; align other targets to the contract demonstrated
by IDPA where their definition origins differ.

The source and history support that priority. `IDPA.primary_zone` is `-0`, and
its body `-0` circle is defined at `(0,0)`. Commit `6d0c72a` (“Shift IDPA zones
so body-0 center is the origin”) moved that circle from `cy=2.0` to `cy=0.0`
and the head center from `12.375` to `10.0` inches. Commit `41f8587` added
`TargetFrame.origin_offset`; `simple_train.py` prompts for a fifth click at the
body-0 center and stores the offset so `to_target()` returns coordinates
centered on that clicked point. The IDPA score path passes these coordinates to
`ScaledTarget.score`; because body `-0` is centered at zero, its score is
aligned. The simple-train overlay multiplies definition-zone centers by scale
and projects them through the same body-0-centered frame, which is correct for
IDPA's current definition.

This makes the shared remediation narrower: preserve the IDPA fifth-click and
zero-offset primary-zone behavior; correct only generic target-to-application
conversion and callers that currently pass offset definition coordinates
directly into an A-zone-centered frame. USPSA body A remains defined at
`(0,2.0)` in full-scale silhouette-centered coordinates. At 1/5 scale its
dimensions are `1.182 x 2.204 in`; after subtracting its primary center, its
application-frame bounds are `x ±0.591`, `y ±1.102`. The current generic
reference helper centers the calibration corners at zero, but the scorer
uses the offset definition center. B-8's primary 9-ring is centered at zero
and should remain numerically unchanged. Derive conversions from each target's
primary zone; don't alter official dimensions or special-case IDPA.

## Contract

Use **printed-target inches, origin at the selected target's primary-zone
center, +x right, +y up** as the application coordinate system. This matches
`CLAUDE.md`'s coordinate chain and the calibration UX, which clicks the
engraved primary zone. Keep `TargetSpec` definitions in their existing
full-scale definition frame. At the boundary to `TargetSpec.score`, convert
from application coordinates by dividing by scale and adding the primary
zone's full-scale center. In symbols, `definition = app / scale + primary_center`.
The inverse conversion is `(definition - primary_center) * scale`.

For USPSA body A, definition coordinates are inches from the silhouette
center, and A is centered at `(0, 2.0)`. At 1/5 scale its printed dimensions
are `1.182 x 2.204`; its application-frame bounds are `x ±0.591`,
`y ±1.102`. Existing source instead scores with offset bounds
`x ±0.591`, `y -0.702..1.502` while the calibration corners are centered at
zero. This is the four-test discrepancy and a production mismatch.

IDPA is a critical compatibility check, as it has received the most target
work. Its `-0` body circle is already at definition center `(0,0)` (commit
`6d0c72a`, “Shift IDPA zones so body-0 center is the origin”); therefore its
application/definition conversion is identity. The IDPA head zone remains
offset and must be drawn/scored through the explicit conversion. B-8's primary
9-ring is also centered at `(0,0)`. The conversion must be derived from the
selected primary zone rather than special-cased for USPSA.

Custom artwork geometry remains in image-pixel coordinates in its preset
model. Any artwork-to-target projection must use the same explicit application
frame when projected through `TargetFrame`; do not rewrite artwork source
points or user-authored presets. Verify whether all artwork hit mapping paths
already use a shared conversion before implementing.

## Calibration persistence and compatibility

Add an explicit calibration schema/version and coordinate-frame identifier to
`TargetFrame` serialization. New records identify `printed-inches,
primary-zone-centered`, the target key and the primary-zone key used when
calibrated. Keep homography outputs and persisted target points in that
application frame. Reject a new record whose target/primary-zone identity does
not match the active setup.

Legacy records have no coordinate-frame marker. Load them under the historical
calibration convention: the saved homography maps to the coordinates represented
by its saved `target_points`; do not shift its matrix or silently reinterpret
those points. For known legacy calibrations created from `azone_reference_points`,
that frame is primary-zone-centered. Mark the record as legacy in memory and
apply the same explicit conversion at the scoring boundary. If legacy metadata
cannot establish the target/primary-zone identity, preserve inspection/export
but require recalibration before scoring rather than guessing. Saving a loaded
legacy calibration should either preserve its legacy marker until explicit
recalibration, or perform a verified conversion and write a new version; never
upgrade by relabeling only.

Before implementation, inspect fixtures and representative user-data examples
for schema-less profiles, especially any manually supplied `target_points`,
ArUco references, and non-USPSA keys. Do not alter `~/.dryfire` during tests.

## Affected consumers and files

| Area | Files to review/change | Contract impact |
|---|---|---|
| Definitions and conversion | `src/opendryfire/targets.py` | Keep official/custom target-definition coordinates; add central conversion helpers around scoring. Preserve dimensions and zone ordering. |
| Homography, calibration, masks, persistence | `src/opendryfire/geometry.py` | Generate primary-zone-centered corners including the zone center; version and validate coordinate metadata; make mask corners and round trips use the same frame. |
| Main CLI calibration and scoring | `src/opendryfire/cli.py`, `src/opendryfire/cli_mvp.py` | Calibration, shot scoring, preview masks and calibration reload must share the contract. |
| GUI MVP scoring and overlays | `src/opendryfire/simple_train.py`, `src/opendryfire/ui.py` | Zone centers, hit coordinates, labels, origin-offset controls and overlays must be transformed consistently. |
| Artwork mapping | `src/opendryfire/artwork.py`, `src/opendryfire/artwork_editor.py` | Keep preset pixels intact; audit projection/mapping to target frame and custom-zone center semantics. |
| Locks and saved sessions | `src/opendryfire/target_lock.py`, `src/opendryfire/session.py`, `src/opendryfire/generic_session.py` | Confirm lock-embedded frames and persisted shot coordinates carry or inherit the right frame identity. Do not reinterpret historical records. |
| Test fixtures and acceptance | `src/tests/test_geometry.py`, `test_integration.py`, `test_target_lock.py`, `test_session.py`, `test_simple_train*.py`, GUI/artwork tests | Cover conversion, all built-in primary-zone centers, overlay/scoring alignment, schema migration, mismatch rejection and legacy round trips. |
| User/design contract | `CLAUDE.md`, `docs/DESIGN.md`, README if needed | State one canonical coordinate frame and migration/recalibration behavior. |

## Option assessment

1. **A-zone-centered application frame with conversion at scoring boundary
   (recommended).** Smallest architectural correction: it honors the existing
   documented calibration frame and reference-corner helper. The target library
   retains source dimensions and definition coordinates. UI overlays must
   convert zone centers into the app frame before `to_image`; scoring converts
   in the opposite direction. IDPA body -0 and B-8 remain numerically unchanged.
2. **Move the entire application to target-definition origin.** This would
   require changing calibration reference points, every persisted homography's
   interpretation, overlays, shot coordinates, masks, and custom mapping. It
   conflicts with `CLAUDE.md` and is broader, with higher legacy risk.

The proposal does not change physical target dimensions or select new origins
for custom artwork implicitly. Custom targets need an explicit primary-zone
center/reference rule; reject ambiguous artwork-to-scoring conversions until
that rule is defined.

## Implementation sequence

1. Inventory calibration and lock schemas, call sites, artwork projections and
   session coordinate consumers; establish fixtures for legacy data without
   accessing real user data.
2. Add pure forward/inverse coordinate conversion helpers and document units.
   Verify USPSA, IDPA and B-8 numerical examples before wiring consumers.
3. Make new calibration reference points and homographies explicitly
   primary-zone-centered. Align masks, overlays and scoring conversions.
4. Add versioned calibration serialization, strict identity validation and the
   safe legacy policy above. Test load/save without rewriting legacy files.
5. Update affected tests only after the contract is implemented. Correct the
   four scoring/aspect-ratio tests to assert measured zone bounds and known
   coordinate transforms; retain wrong-transform detection.
6. Run focused geometry, calibration, lock, artwork, CLI and GUI suites, then
   the full synthetic suite. Inspect GUI overlays for USPSA and IDPA and verify
   old calibration fixtures remain stable or are rejected with an actionable
   recalibration message.

## Acceptance criteria

- One named coordinate frame is used end-to-end: printed inches centered on
  the active primary zone, +x right and +y up.
- `azone_reference_points` maps exactly to the active primary-zone bounds,
  including nonzero `cx/cy` definition offsets.
- At each built-in scale, application-space scoring matches independent
  calculations of definition-space zones. IDPA and B-8 values remain unchanged
  because their primary-zone centers are zero.
- Visible zone overlays, mapped shot markers, masks and scoring agree for
  frontal and oblique synthetic views.
- New schema records identify version, coordinate frame, target and primary
  zone. Unknown or mismatched frames fail loudly.
- Legacy schema-less data is not rewritten or shifted on load; verified legacy
  frames preserve their mapped coordinates. Ambiguous profiles require
  recalibration before scoring.
- Artwork source files/pixel geometry, physical dimensions, runtime
  dependencies and distribution packaging are unchanged.
- Focused and full synthetic regression pass; GUI visual acceptance covers
  USPSA and IDPA.
