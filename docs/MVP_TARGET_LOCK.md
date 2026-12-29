# MVP: persistent target lock + simple drill loop

Branch: `feature/mvp-target-lock` (from `feature/platform-compatibility`).

## Goal

A usable training loop as soon as possible:

1. Hang a real target (IDPA / USPSA-style).
2. One-time (or occasional) four-corner click to lock the target plane and scale.
3. Persist the lock (camera identity + format + homography + zones).
4. Define a simple drill, e.g. "3 body + 1 head" (order optional).
5. Start → random 5–10 s delay → beep → record required hits (laser + acoustic fusion) → results → optional repeat.

Voice "ready" and full automatic target detection are deferred.

## Accepted for v1

- Manual four-corner click (not full automatic silhouette lock).
- SIRT red laser — existing red-channel + halo-margin detector.
- Typical room lighting; distance/angle driven by what the camera and detector reliably support.
- IDPA / body+head zones from the target library (USPSA A / A-head map cleanly if a dedicated IDPA spec is not yet in-repo).

## Work order

1. **Laser verification path** — confirm SIRT dots are detected under the user’s lighting; harden only what fails.
2. **Persistent four-corner lock** — save/load TargetFrame with camera identity + format; re-validate on later runs; force re-click only when invalid.
3. **Simple drill language + run loop** — required zone counts, optional order, random delay, beep, collect hits, optional repeat.
4. **First-run flow polish** — shorten install → first scored string.

## Non-goals on this branch

- Distribution packaging (P7)
- Windows hardware acceptance beyond what already landed in P6B
- Raspberry Pi
- Voice commands
- Full automatic target detection

## Invariants to preserve

- Audio-only timing (beep and click on the same stream).
- Shot requires flash + click within the pair window.
- Fail loudly; never silently substitute a missing camera or a bad calibration.
- Redness measured on dilated halo; single definition of redness.
- Coplanar reference points (target face corners).
