# opendryfire — design notes

Why each part is the way it is, including the measurements behind the constants
and the things that were tried and rejected. Written so a threshold can be
changed later on evidence rather than vibes.

## 1. Timing comes from audio, not video

Measured on this machine (`dryfire probe`):

| Camera | Requested | Measured |
|---|---|---|
| MacBook Pro (idx 0) | 1280x720 @ 60 | **29.7 fps** |
| iPhone 17 Continuity (idx 1) | 1280x720 @ 60 | **30.0 fps** |

Both cap at 30fps whatever is requested. That is 33ms of quantisation, plus a
variable AVFoundation pipeline delay, against a plan whose par ladder moves in
0.1s steps.

So the start beep is played and recorded on the same input stream as the striker
click, and the draw time is the difference between two events on one clock. Both
events carry identical latency, so it cancels exactly. This is what a real shot
timer is — an acoustic instrument.

A consequence worth stating: video timestamps are never used for timing
anywhere, only for pairing within a ±150ms window.

## 2. Detection thresholds are measured, not guessed

The room is warm-lit with cherry wood shelving and a bamboo table — a
red-dominant background, i.e. the worst realistic case for a red laser. Sweeping
a real capture:

| brightness ≥ | red margin ≥ | false blobs |
|---|---|---|
| 230 | 12 | 852 |
| 240 | 25 | 411 |
| 248 | 40 | 50 |
| **248** | **60** | **0** |

The separating insight: incandescent light is broadband, so warm surfaces top
out around 48 "redness" (mean R minus max of mean G/B). A 635nm laser is
monochromatic and lands far above that. Brightness alone does **not** separate
them — the bamboo table has specular highlights reaching R=238.

Defaults are therefore 248 / 55. `dryfire autocal` re-derives both against the
actual room, because these are specific to one camera and one set of lamps.

### Red dominance is tested on the halo, not the peak

A <5mW dot at close range saturates its own core to white, so the brightest
pixel is often (255,255,255) with no red dominance at all. ShootOFF's published
algorithm tests colour at the peak pixel, which fails on a close bright dot. The
component is dilated by 5px first and dominance measured over that ring.

## 3. Homography reference points must be coplanar

The one place a plausible-looking setup silently produces wrong numbers.

A homography maps one *plane* to another. With the camera ~1m away at 20° off
axis, reference markers sitting 20mm behind the target face displace a hit by
about 7mm — 0.28", roughly a quarter of a 1/5-scale A-zone. Invisible in the
output; corrupts a phase of training.

So the default reference is the target's **own engraved A-zone**, which cannot
be out of plane with itself. ArUco is supported but only for genuinely flat
setups (paper target and markers on one sheet, taped to a wall), and
`dryfire targets --markers` prints that warning next to the file it writes.

### Auto-detecting the silhouette was tried and rejected

Segmenting the cream PLA target by brightness and saturation looked obvious.
Measured:

| Surface | Saturation | Value |
|---|---|---|
| PLA target | 77 | 147 |
| Bamboo table | **74** | 99 |
| Cherry wood | 160 | 61 |

The table is within 3 points of the target's saturation, so the segmentation
bleeds into it and the "target" contour swallows the desk. Dropped in favour of
four explicit clicks with a magnifier.

## 4. Sensor fusion is what makes it trustworthy

| Camera | Mic | Verdict |
|---|---|---|
| flash | click | scored shot |
| — | click | slide rack, or a miss off the target |
| flash | — | **rejected** — not a shot |

A stray reflection has to arrive within 150ms of a striker fall to be believed,
and ambient light does not coordinate itself with a trigger finger. This is why
the false-positive problem is tractable in a red-lit room at all, and why
thresholds only need to be good rather than perfect.

`--no-audio-gate` disables it for rooms too noisy for the click detector, at the
cost of that protection.

## 5. Click detection uses an energy *ratio*, not a difference

First implementation used spectral flux against a median/MAD threshold. It fired
constantly on room noise, because a raw energy difference has no sense of scale.

Replaced with: high-pass at 1.8kHz, then require this block's RMS to exceed the
running median by 6×. A striker fall is a 10-100× spike in HF energy; room noise
wanders by well under 2×. Being a ratio, it is scale-invariant — the same
setting works in a quiet room and a noisy one with no per-room tuning.

Clicks are excluded from their own baseline history, or a burst of fast reps
would progressively deafen the detector.

## 6. Failing loud beats failing plausibly

A silently mis-scaled target corrupts every number derived from it, for as long
as nobody notices. The same failure mode exists throughout this code, so several
places refuse to guess:

- `find_beep_onset` returns `None` when no beep is audible, and the rep is
  discarded. An earlier version took the loudest window unconditionally and duly
  "found" a beep in pure noise — a test now pins this.
- `build_homography` reprojects the points it was just built from and rejects
  the fit if they do not land. `cv2.findHomography` does *not* reliably return
  `None` for collinear input; it returns a matrix that maps none of them
  correctly.
- Calibration scale is checked against the block's target scale before a session
  starts, so a 1/3 calibration cannot be used to score a 1/5 block.
- Camera property writes are read back and reported as `IGNORED` when the driver
  discards them, rather than assumed to have worked.

## 7. Things that are limits, not bugs

**Multi-shot strings cannot produce a true split.** A striker-fired pistol is dead until
the slide is cycled. The rack is timed and subtracted, which is repeatable and
useful, but it is not a live-fire split and blocks that use it should say so in
their own warning text.

**Only the break is observable.** The laser is off during aiming, so a single
shot cannot report pre-break wobble. Every camera-based system shares this. The
plan already routes around it by reading group shape over 10 shots. A true
pre-break trace needs a SIRT-class pistol with a continuous take-up laser —
different hardware.

**Manual exposure is unavailable.** `CAP_PROP_EXPOSURE` writes return -1 on both
cameras; AVFoundation via OpenCV does not expose it. Compensated with red
dominance and the target-plane mask. A UVC webcam with manual exposure, or the
Reolink's own web UI, would remove this constraint — the Reolink's RTSP
buffering latency would normally be disqualifying, but since timing comes from
audio it does not matter here.

## 8. Test strategy

154 tests, no hardware. Synthetic frames model the awkward physics rather than
the easy case:

- a dot whose core is blown to white with red only in the halo
- a 100ms pulse spanning 3 frames at 30fps and 6 at 60fps
- a dropped frame mid-pulse
- a cream PLA target rendered against warm cherry wood and a bamboo table
  (a red-dominant background, i.e. the hard case for a red laser)

and synthesised audio models a striker click as a broadband burst with a 1.5ms
exponential decay over pink-ish room tone.

The tests that matter most are the round-trips in `test_integration.py`: a
rendered dot at a known target position, scored back into inches. They are the
only thing that catches the class of bug where every unit passes and the system
still reports a low-left group as high-right.

## 9. Cameras are addressed by name, not index

macOS assigns capture indices by enumeration order, and a Continuity Camera
enters and leaves that list as the iPhone connects, sleeps, or is picked up. A
saved `--camera 1` therefore silently becomes the built-in webcam — and since
calibration is stored per *profile*, not per camera, the wrong lens gets scored
through the right homography. Every number stays plausible and is wrong.

`AVCaptureDevice.devicesWithMediaType:` returns the same list, in the same
order, that OpenCV's AVFoundation backend indexes into. Verified on this
machine: both report exactly `[MacBook Pro Camera, iPhone Camera]`. Note that
AVFoundation's *discovery session* API additionally returns Desk View cameras,
which OpenCV does not enumerate — using that list would shift every index by
one, so the legacy API is the correct one to match against.

Fallbacks: pyobjc → `system_profiler SPCameraDataType` → bare indices.

### Cross-platform discovery records

Discovery results use `VideoDevice` as a platform-neutral record: display name,
OpenCV index, backend hint, optional stable identifier, advertised formats, and
an `IdentityStatus`. Existing positional construction and numeric `--camera`
selection remain supported. Duplicate display names are ambiguous and must be
resolved with a more specific name or a numeric index.

The status describes evidence for the device-to-index mapping. `verified`
means the platform adapter has a demonstrated mapping to the selected OpenCV
backend; `unverified` means a native device was enumerated but index ordering
has not been proven; `unavailable` means discovery could not establish an
identity. A stable identifier is metadata, not proof that OpenCV opened that
device. Unknown mappings must never be presented as verified.

The current macOS AVFoundation ordering, format-based identity check,
`system_profiler` fallback and Continuity Camera effects remain intact. Windows
Linux discovery enumerates `/sys/class/video4linux` and records numeric V4L2
node indices for OpenCV `CAP_V4L2`. `/dev/v4l/by-id` links are retained as
optional metadata, but do not prove that OpenCV index ordering matches the
device identity; Linux records therefore remain `unverified`. Windows Batch
20B uses the OS-provided SetupAPI camera-interface list, with friendly name or
device-description text and the interface path as an optional stable ID. This
requires no new Python package. SetupAPI enumeration order is not OpenCV's
DirectShow order, so every Windows record is `unverified`; names are useful for
display and selection diagnostics but do not prove which OpenCV index they
address. Numeric index selection remains explicit. Any future optional
executable or library must receive a separate redistribution and license
review.

SetupAPI calls must declare ctypes argument and return types, especially the
pointer-sized `HANDLE` return from `SetupDiGetClassDevsW`; default ctypes integer
returns can truncate handles on 64-bit Windows. The first detail query is a
size probe and normally reports `ERROR_INSUFFICIENT_BUFFER` (122), which is
expected. `ERROR_NO_MORE_ITEMS` (259) from interface enumeration means a valid
empty/end result; other failures are surfaced as sanitized operation names and
numeric Windows error codes. The device-info set is always destroyed in a
`finally` block. The camera interface GUID is KSCATEGORY_VIDEO_CAMERA and
enumeration uses `DIGCF_PRESENT | DIGCF_DEVICEINTERFACE`.

For comparison with Windows PnP tools, camera-interface enumeration should be
checked against present devices in the imaging/camera device classes. These
lists can differ: SetupAPI's camera interface category describes interfaces
usable for capture, while a PnP class listing can include nodes with no active
capture interface. Their order is never evidence for OpenCV index mapping.

Acceptance tests for platform adapters:

- mock native enumeration success, empty results, exceptions and malformed
  records; failures return no misleading devices and keep numeric selection
  usable;
- verify repeated and duplicate display names remain ambiguous;
- verify stable identifiers are optional metadata and do not imply verified
  OpenCV mapping;
- verify records retain backend hints and report unverified mappings until an
  adapter proves the index relationship;
- retain macOS AVFoundation ordering, system_profiler fallback, unique-format
  identity checks and Continuity preflight behavior;
- on Windows and Linux ARM64 hardware, compare listed devices with actual
  OpenCV opens, including multiple cameras, reconnect/reorder, delivered
  formats, and stable-ID persistence; record backend and OS versions;
- verify numeric indices still open through the existing capture path on all
  supported platforms.
- Windows: mock SetupAPI enumeration, friendly-name fallback, duplicate names,
  empty/error results, and verify returned device paths are stable metadata
  while OpenCV identity remains unverified. Hardware acceptance must compare
  each listed device to OpenCV opens without relying on enumeration order.

These are discovery and identity tests only. They do not alter frame capture,
laser detection, calibration, timing, or scoring.

### Center Stage is a correctness bug, not a cosmetic one

Continuity Camera's Center Stage crops and pans the frame to follow people. Under
a saved homography that silently changes the pixels-to-inches mapping mid
session. It can be read and disabled programmatically:

```python
AVCaptureDevice.setCenterStageControlMode_(1)  # 1 = App
AVCaptureDevice.setCenterStageEnabled_(False)
```

Control mode `App` scopes this to the process, so video calls keep their
setting. `preflight()` does this for Continuity devices and warns if Portrait
or Studio Light are also active. Control Center can still override it, which is
why the runtime drift detector remains the backstop.

### Frame rate is not negotiable through OpenCV

The iPhone's formats advertise 60fps at 1920x1080 and 1920x1440, but OpenCV's
AVFoundation backend delivers 30fps whatever is requested — measured across
five resolution/rate combinations. Since timing is acoustic this costs nothing;
30fps still yields 3 frames per 100ms pulse. Capturing through AVFoundation
directly would recover 60fps but is a capture-layer rewrite for no gain on the
headline metric.

Continuity also renegotiates resolution between sessions — the same request
returned 1920x1440 once and 1920x1080 later. `CameraInfo` always reports what
was actually granted rather than what was asked for.

## 10. Threshold calibration must be capped

Second room, second lighting setup, and a new failure mode: a wireless charger's
red LED sits at redness 158, against warm ambient surfaces at ~48. Uncapped,
`calibrate_scene` chose a margin of **201** to clear it.

That number is worse than useless. A margin that high would reject the laser
along with the LED — trading a visible false-positive problem for invisible
blindness, where a missed hit is indistinguishable from not having fired.

So the margin is capped, and when the cap binds the report says so, gives the
offender's bounding box, and recommends fixes in order: remove the red light
from view, or calibrate the target plane first so the mask excludes everything
off-target.

The figures in the paragraph above (LED at 158, ambient at ~48, dot at 120-200)
are all *per-pixel* redness, and the original cap of 120 was set in those units.
That was wrong, and §10a is what it cost.

This also reordered the documented workflow. It used to be
spike → autocal → calibrate; it is now **calibrate → autocal → spike**, because
autocal is much better informed once it can restrict itself to the target plane.

Testing dominance over a *dilated halo* rather than the peak pixel does most of
the work by itself: small point sources like an LED are rejected anyway, because
dilating a 6x6 blob by 5px pulls in enough dark surroundings to drag its mean
redness below threshold. That is the primary mechanism, not a side effect — see
§10a, where treating it as incidental is exactly what went wrong.

## 10a. The margin must be measured in the units it is tested in

Reported from a real session: `autocal` ran, then `spike` detected nothing at
all, while the calibration report said *"Clean: nothing in this room reads as a
laser."*

`calibrate_scene` derived the margin from the maximum **per-pixel** redness in
the scene. `find_blobs` tests the **mean redness of a blob's dilated halo**.
Those are different quantities, and the halo mean is far lower, because dilating
a small bright thing pulls in the darker background around it. Measured on the
frames from that room:

| | per-pixel max | halo mean |
|---|---|---|
| bamboo target stand | 78 | 42 |

So a margin chosen on the left-hand column was enforced against the right-hand
one. Autocal picked **98.8** from an object whose halo mean was 42 — and the
margin the detector then enforced was more than twice the number the offending
object actually presents to it.

Two things made it worse:

- The candidate screen ran at `r >= 200` while the chosen `bright_threshold` was
  250. The redness-78 pixels on the stand sit at r = 200-248 and the detector
  never examines them, so the margin was raised to clear an object the
  brightness threshold had already excluded. Among pixels actually at r >= 250,
  the worst redness was 52.
- The cap did not bind, because 98.8 < 120 — and 120 was itself a per-pixel
  number, so it could not have bound in the right place anyway.

**The margin now comes out of `find_blobs` itself.** Calibration builds a probe
detector at the chosen threshold with the margin disabled, and takes the worst
`Blob.redness` it reports. One implementation, one definition of "redness"; the
two cannot drift apart again.

The cap is restated in halo-mean units, `MAX_USABLE_MARGIN = 55`:

| | halo-mean redness |
|---|---|
| synthetic reference dot | 66 |
| small red LED on a charger | 39 |
| bright warm bamboo surface | 0 (excluded by `max_area`) |
| **real 635nm dot** | **not yet measured — see §15** |

55 is therefore chosen as "never require more than the shipped default", which
§2 measured at 248/55 with zero false blobs and working detection. That is a
conservative bound, not a measurement of the laser. The number that would
justify it directly — the halo-mean redness of a real dot — has never been
captured, because the diagnostic built to capture it was saving the wrong
frame. Tighten this constant once §15's crops exist.

### Counting false blobs cannot show a calibration is good

The deeper problem was the self-check. It counted false positives after
choosing thresholds, and a detector that sees *nothing* has none — so the
strictest possible config scored perfectly and printed "Clean".

`sees_reference_dot` now stamps a modelled dot into a real captured frame and
puts it through the real `find_blobs`. If the config cannot see it, the report
leads with `BLIND` and says not to shoot against that calibration. The dot is
added to the frame rather than drawn over it, so a dot stamped on an
over-exposed background comes out correspondingly harder to detect — which is
the honest answer, because a room that bright really does hide the laser.

## 11. Hit chimes must be inaudible to the shot detector

Audible feedback lets you keep your eyes on the front sight rather than a
screen. But the microphone is listening for striker clicks, and **a sharp
ping is acoustically a click** — a broadband transient. Played naively, a hit
chime scores a phantom shot, which plays another chime.

Two independent defences:

1. **Spectral.** Chime fundamentals stay well below the detector's 1.8kHz
   high-pass. This was set by measurement, not theory — a 4th-order Butterworth
   is not a brick wall. Measured peak block HF energy as a ratio against a quiet
   room floor, where detection fires at 6:

   | tone | ratio | outcome |
   |---|---|---|
   | 880 Hz | 7.1 | **detected** — too close to the corner |
   | 587 Hz | 1.5 | safe |
   | 440 Hz | 0.5 | safe |

   The ceiling is 700Hz. The first attempt used 1318Hz and failed.

2. **Envelope.** The attack, not the tone, creates the broadband energy. Every
   chime uses a 12ms raised-cosine attack. A test asserts the *rectangular*
   version of the same tone IS detected, so the ramp is demonstrably doing work.

3. **Muting.** The detector is muted across the chime plus a tail, before
   playback starts. In timed mode there is no live listener, so instead the next
   rep waits for the chime to finish — otherwise the tail lands inside the next
   recording and that draw time comes out near zero.

## 12. Click detection needed the same treatment as the camera

Testing the chimes acoustically produced a result that had nothing to do with
chimes: **5 false clicks in 3 seconds of silence**. The chime figures (3, then 1
with muting) were *below* the ambient rate. The detector itself was the problem.

Measuring the actual room:

| statistic | high-passed RMS |
|---|---|
| median | 2.0e-5 |
| p99 | 3.3e-4 |
| worst transient | 3.0e-3 |

A 150x spread between median and worst. That breaks the assumption behind the
ratio test: `max(ratio * median, floor)` resolves to `max(1.2e-4, floor)`, so
the **floor decides**, and raising the ratio from 6 to 50 changed the false
count from 6 to 4. The synthetic tests missed this because they modelled room
tone as clean pink noise, which has almost nothing above 1.8kHz.

Measured against the real recording:

| floor | false clicks / 10s |
|---|---|
| 2e-4 (old default) | 5 |
| 4.6e-3 (room max x1.5) | **0** |

So `dryfire audiocal` does a two-class calibration — record the room, record
actual dry fire, place the floor at the geometric midpoint — exactly mirroring
what `autocal` does for the camera. When the two classes overlap it reports the
overlap instead of picking a threshold inside it, and biases the floor *above*
the room, because a missed press is visible to the shooter while a phantom one
silently corrupts a draw time.

The default floor moved from 2e-4 to 5e-3 for the same reason: still 10-100x
below a real striker fall, but above the ordinary transients of a quiet room.

Worth noting that sensor fusion already contained the blast radius — a click
with no flash is treated as a slide rack, not a shot — so phantom clicks were
never going to invent hits in Block F. They would have corrupted *timing* in
Block B, where the first click after the beep is the draw time.

## 13. Distance must not decide where a shot ends

Reported from a real session: one press scored as two hits. Cause was in shot
assembly — a blob further than `link_radius_px` (40px) from the previous frame's
blob was treated as a *new* shot, closing the open one and opening another in
the same call. The refractory window could not stop it, because that check had
already passed earlier in the same frame.

The model was simply wrong about the physics. A laser cartridge emits exactly
one pulse per trigger press, and a striker-fired pistol cannot fire again until
the slide is cycled. Two shots are therefore *seconds* apart, never 33ms. A
muzzle that dips or swings during the ~100ms the laser is lit moves the dot a
long way, and that is one shot with drift, not two shots.

Shot boundaries are now decided by **time**: any blob within `max_pulse_s`
(350ms — generous against a ~100ms pulse, far below a slide rack) extends the
open shot however far it moved. `link_radius_px` survives only to pick *which*
blob to follow when several are visible. The movement is still recorded, as
`Shot.drift`, because it is real information about follow-through — it just is
not a second hit.

## 14. Sound must not imply knowledge the program does not have

The same session: shots landing on the wall, off the target entirely, played the
rising "hit" chime. That was by design and the design was wrong.

`spike` runs *before* calibration, so there is no homography and nothing knows a
hit from a miss — but it was playing the A-zone chime for every detection. A
rewarding sound for a shot on the wall is worse than no sound, because it
asserts something false.

There is now a neutral `seen` tone for that case, and `spike` prints a line
saying the tone means "laser seen", not "hit". During a real `run` the geometry
exists, so hits and misses already sounded different; only the pre-calibration
path was misleading.

Incidentally the report confirmed something useful: the laser detects cleanly
against a dark maroon wall, not just the cream PLA target. The wall measures
R=77 with redness 48 — far below the 248 brightness threshold, so it cannot
trigger detection itself while still showing the dot.

## 15. A diagnostic that cannot show its evidence is worse than none

`dryfire spike` prints "Saving a crop of every detection so false positives are
visible" and then saves, for every detection, a picture with no laser in it.

`LaserDetector.push` returns a Shot when the pulse *ends* — `gap_frames + 1`
frames after the dot was last seen, so at 30fps the caller is holding a frame
from ~165ms after the break. `cmd_spike` cropped that frame. Every crop the tool
has ever written shows the target at the right coordinates with the laser
already dark.

The cost was not just a useless file. The crops were the only physical record of
what detection was doing, so they got read as though they showed dots — and the
bright target surface inside them was measured and reported as laser redness.
A diagnostic that produces confident-looking wrong evidence is worse than one
that produces none, because the wrong evidence gets used.

`LaserDetector.open_shot` now exposes the pulse in progress, and `spike` takes
its crop on the frame where the shot *opens*. The position is identical — the
hit point is fixed at the break and does not move as the pulse runs — so only
the pixels change, from "target, no laser" to "target, laser lit".

This is the same shape of failure as §10a's self-check: both were verification
steps that could not fail, and both were trusted because they existed.

## 16. The camera's report of its own format is not evidence

Symptom: `dryfire spike` framed the target differently from `dryfire calibrate`
— the top of the silhouette was cut — while both commands request the same
1920x1440 and both printed it.

Both were telling the truth about what they *asked* for. Measured, with the
iPhone Continuity Camera on OpenCV 5.0 / AVFoundation:

| request | `cap.get` reports | frames actually delivered |
|---|---|---|
| 1920x1440 | 1920x1440 | 1920x1440 (usual) |
| 1920x1440 | 1920x1440 | **1920x1080** (3 opens in ~25) |
| none | 1920x1080 | 1920x1080 (the device default) |

The property read-back echoes the request whether or not the session took it,
so `CameraInfo` was reporting a number that had never been observed. Two
candidate causes were tested and are **not** it: Center Stage (toggled on,
captured, toggled off, captured — 1920x1440 both times) and the order of the
`set`/`get` calls (12 further opens, 6 interleaved and 6 batched, all clean).
The trigger is still unknown; it appears to be a race in format negotiation.

The two formats are not the same view at two sizes. Frames captured back to
back in each and aligned by normalized cross-correlation (0.998) give

    x_16:9 = 0.90 · x_4:3 + 96        y_16:9 = 0.90 · y_4:3 − 108

— the 16:9 stream is the 4:3 one scaled 0.9, cutting ~120 rows off the top and
the bottom and showing ~107px more on each side. That is the cut-off head.

Through the calibration actually saved on this machine, scoring 16:9 pixels as
if they were 4:3 moves the A-zone centre by 0.90", the top-left corner by
0.76" and the bottom-right by 1.10" — on a printed A-zone 1.18" wide by 2.20"
tall, or 3.8–5.5" at the 15yd equivalent. It reads as an ordinary high group.
Nothing in the run would have looked wrong.

So: size is now measured from a delivered frame (`Camera._configure`), the
property is recorded only as a claim and reported as `LIED` when the two
disagree, and `frame_size_problem` compares the live stream against the
`image_size` the calibration recorded — fatal in `run` and in a masked
`autocal`, a warning in `spike`, which scores nothing.

The re-apply loop in `_configure` is opportunistic. The failure has not been
reproduced on demand, so nothing depends on the retry working; what the
correctness rests on is measuring the result and refusing to score through the
wrong one. This is §6 again: the read-back existed, looked like verification,
and could not fail.

## 16a. Refusing to score through the wrong format is not enough

Reported as a calibration that would not take: `run` refused with

```
this calibration was built on 1920x1080 frames but the camera is delivering
1920x1440 ...
```

on a profile that had been calibrated the same evening. The shooter's reading
was that the calibration was stale. It was the opposite — it was the *newest*
file on disk, and it was wrong.

`~/.dryfire/calibration/b-draw.json` had been written twice: once at 21:59
recording `image_size [1920, 1440]`, and again at 23:05 recording
`[1920, 1080]`. The 23:05 run is one of the ~1-in-8 opens from §16 that lands
in the device's default format. `_format_warnings` did say so —

```
  ! asked for 1920x1440; this device is sending 1920x1080
```

— and then `cmd_calibrate` opened the click window and saved anyway, over the
good file.

§16 made the wrong format impossible to *score* through. It left it possible to
*record*. Those are not the same hole, and the second one is worse in a
specific way: the artefact it produces is indistinguishable from a good one
after the fact. The corners really were clicked in that view, so the
reprojection error is perfect; the `image_size` field is honest about a format
nobody chose; and every later command sees a valid calibration disagreeing with
a live stream and reports the *stream* as the problem. The one moment the
evidence exists is while the camera is still open, and that is the moment the
old code spent on a warning line among several.

`calibration_format_problem` refuses there instead, *before* the corners are
clicked — placing four points is a minute of the shooter's time and all of it
is void. Asking for the delivered size explicitly (`--width 1920 --height
1080`) is allowed and is the escape hatch, on the same principle as a bare
`--camera 1` in §18: a format someone named is a choice, a format that arrived
on its own is an accident.

The general shape, and it is §6 and §18 again: a check that fires everywhere
the bad value is *read* still leaves the bad value being *written*, and a
persisted artefact outlives the context that would have explained it.

## 17. `max_area` was a guess wearing a measurement's clothes

Symptom: hits drawn several inches from where the laser visibly landed, a 2.6"
x 2.7" group on a printed target 3.62" wide, six of ten shots lasting a single
frame, and four showing 128–153px of "drift" inside one 33ms pulse.

The overlay draws each shot at `tf.to_image(x, y)` — the exact pixel detection
returned — so the geometry could not be adding the offset. Detection was.

Measured from the spike crops of that session: the laser's above-threshold
footprint was **at least 9,556 px**, and every one of those regions ran past the
edge of its 120x120 crop, so the true figure is larger. `max_area` was 4000.
`find_blobs` dropped the region for being too big, silently, and then scored
whatever fragment of its edge survived — the engraved A-zone borders and the
zone letters are dark enough to cut a splash into pieces, and a piece is small
enough to pass. Reproduced on the real scene with the real code:

| glow radius | region over threshold | reported |
|---|---|---|
| 45px | 2,987 | correct, 0.03" off |
| 85px on the A-zone | 14,577 | main region rejected, 193px scrap |
| 85px over the 'C' | 9,677 | 121px fragment **62px away** → 0.30" off |
| 85px on the A-zone edge | 11,810 | nothing at all |

Two constants were fighting. `autocal` lowers `bright_threshold` to catch the
dot — 248 → 200 in this room — and a lower threshold makes the above-threshold
region *larger*, which pushes it past the area ceiling. Measured on those same
crops: at 200 the median footprint is 3,946px, at the cap; at 248 it is 21px.
Nothing checked the two against each other.

And the check that should have caught it could not. `sees_reference_dot` stamps
a dot of `REFERENCE_DOT_HALO_PX = 9` — about 254px — and asks whether the config
finds it. It always found it. The dot being thrown away was forty times bigger.
That is the third time this shape of bug has appeared here (§10a, §15): a
verification that cannot fail, trusted because it exists.

The fix is to stop guessing the size:

- `find_blobs` applies the size ceiling *after* the redness test, and records
  what it rejected in `oversized`. A red-dominant region too big to score is
  the laser over-exposed, not a lamp, and `spike` and `run` now say so.
- `spike` measures the dot — footprint, peak, redness, per flash — and writes
  `~/.dryfire/dot.json`. It is the measurement nobody had ever taken.
- `calibrate_scene` sizes `max_area` from that measurement and from the biggest
  red region in the room, placing the ceiling between them, and says which.
  With no measurement it keeps the default and reports it as an assumption.
- `sees_reference_dot` takes the measured radius, so the probe is the dot this
  room actually produces and the check can fail.

Redness moved to a windowed computation (`_halo_redness`) so every candidate can
be measured before the size gate without paying for a full-frame dilation per
component. The value is identical — pinned by a test, because §10a was exactly
what happens when two implementations of "redness" disagree.

Distance matters to all of this, which is worth stating plainly since it is not
obvious: the homography does not care where the shooter stands, but the dot's
brightness follows the inverse square, so shooting closer makes the splash
bigger and pushes it further past whatever ceiling is in force.

## 18. The platform's camera list is not OpenCV's camera list

`devices.py` was built on one claim: that `devicesWithMediaType:` returns video
devices "in the same list, in the same order, that OpenCV's AVFoundation backend
indexes into — verified against both on this machine". It was verified, and it
was true that day. It is not a property of either library.

Measured about an hour apart, same machine, same two cameras:

```
09:xx  AVFoundation: [0] MacBook Pro Camera   [1] iPhone Camera
       OpenCV:       [0] MacBook Pro Camera   [1] iPhone Camera     agree

23:xx  AVFoundation: [0] iPhone Camera        [1] MacBook Pro Camera
       OpenCV:       [0] MacBook Pro Camera   [1] iPhone Camera     disagree
```

`devicesWithMediaType:` follows connection order, so a Continuity Camera that
reconnects moves to the front of it. OpenCV kept the built-in camera at index 0
in both. Identified by format fingerprint, not by trust: only the MacBook offers
1552x1552 and 1760x1328, only the iPhone offers 1920x1440, so opening an index
and asking what it grants says which device it is.

The consequence was the worst available: `dryfire calibrate --camera iphone`
resolved "iPhone Camera" to index 0, opened the **built-in webcam**, and printed
`camera: iPhone Camera (index 0)` — the log confirming the wrong thing. This is
precisely the failure the module's own docstring says name-addressing exists to
prevent, and it survived because the mapping was never checked against anything.

Two changes, because one of them is still an inference:

- `opencv_order` re-indexes the list the way OpenCV enumerates: built-in
  cameras first, then the rest in platform order. Consistent with both
  observations above, and with a backend that discovers by device type.
- `Camera._verify_identity` does not trust that. After opening, it compares the
  size actually being delivered against the formats the named device
  advertises; if some *other* device is the unique one offering that size, the
  mapping is disproved and the open fails with the index that would have
  worked. A size several cameras offer proves nothing and is not treated as
  evidence. A bare `--camera 1` skips the check: it is the escape hatch the
  error message points at, so it cannot be allowed to refuse.

The general lesson is the one from §6, applied to somebody else's ordering
guarantee: an assumption that can be checked cheaply against physical evidence
should be, because the day it stops holding it will not announce itself.

## 19. The camera has to be watched while the rep happens

Reported as "it doesn't work": every rep of `dryfire run B` printed

```
  ready...   click heard but no laser seen — off-target, or the cartridge did not fire
```

on shots that were on target. The microphone heard the striker every time, so
audio, pairing, and the cartridge were all fine. What was missing was the
camera, and the reason was structural rather than a threshold.

`_run_timed` was shaped like this:

```python
while time.perf_counter() < stop:      # 1.2s of reads before the beep
    ...
rep_result = timer.run_rep(listen_seconds=args.listen)   # BLOCKS ~6s
t_cam_end = time.perf_counter() + 0.35                   # 0.35s of reads after
```

`run_rep` opens the full-duplex stream, plays the beep and sleeps until the
recording is full. It is the whole rep. Nothing calls `cam.read()` for its
entire duration — so the camera was read for 1.2s *before* the beep and 0.35s
*after* the listen window closed, and never during the 6.3s in between. The
draw lands at beep + 1.5-2.5s, squarely inside the blind window. The only shot
this arrangement could ever see was one fired before the buzzer or six seconds
late.

The tempting reply is that the frames must still be queued somewhere. They are
not. Measured on the reference Continuity Camera, opening the stream, idling
6.0s with no reads, then draining as fast as possible for 0.35s:

```
frames recovered in the 0.35s drain: 11
per-read ms: 34 33 32 33 36 30 37 34 32 32 35
```

Eleven frames, each taking a full frame period to arrive. AVFoundation
discards late frames rather than queueing them, so the ~180 frames that elapsed
during the gap are gone, and the drain is simply a live read of the room *after*
the laser went out. No drain length could have recovered them; and even a FIFO
deep enough to hold six seconds could not have been consumed in 0.35s.

The fix is to run the audio rep on its own thread and keep reading the camera
on the main one, which is what `_run_untimed` already did with `LiveListener`.
Timing is untouched: it still comes from the single full-duplex stream inside
`run_rep`, and the camera still only ever answers *where*. Measured on the same
hardware, with a real `ShotTimer` rep running:

```
frames read during the 2.0s rep: 71  (29.8/s)
beep heard: True
```

The camera's full native rate, for the whole rep, with the beep still detected —
so hammering `cap.read()` on the main thread does not starve the CoreAudio
callback of the GIL. Detection costs 4.1ms per 1920x1440 frame including the
scoring mask, a 245fps ceiling, so the reads are not the limit either.

Two smaller things follow:

- The message was a lie of omission, and an expensive one: it named two causes
  ("off-target, or the cartridge did not fire") that are both the shooter's
  fault, when the actual cause was that nothing was looking. It now reports how
  many frames were examined and at what rate, so a blind loop can never again
  present itself as a miss.
- This shipped because nothing tested the run loop at all. `test_integration`
  covers pixels->inches->score, and every stage passed while the system as a
  whole could not see. `test_run_loop.py` drives `_run_timed` with a fake
  camera and a fake timer and asserts the camera is read *during* the listen
  window — the one fact no unit test was in a position to notice.

## 20. A discarded rep is a missing measurement, not a failed one

Reported twice in one evening as "did I advance?" — with the answer both times
being no, on blocks that looked like they should have:

```
B | 10 reps | best 0.89s, avg 2.17s | 8/10 clean
  9/9 in the A-zone (100%).
```

`clean_to_advance = 8` of `of_reps = 10`, and the summary says 8 of 10. It
still did not drop. Replaying the ladder against the saved session shows why:

```
  4    -    -     False  False   3/3     <- discarded, no beep
...
ladder saw 9 reps (window needs 10); final par 2.50s; drops: none
```

`ParLadder.record` returns False unless the window is full, and only *valid*
reps are recorded — a rep with no beep has no start time, so there is nothing
to judge and it is correctly not judged. But the block ran `for i in
range(args.reps)`, so a discarded rep consumed one of the ten. The window
could then never fill, and **a single discard made the block unable to advance
at all, whatever was shot in it.**

The rate is not negligible. Across every session on disk:

```
total reps 103, discarded for no beep 10  =  10%
```

all ten of them in timed blocks — 10 of 60, **17%**. (The untimed F-blocks
never play a beep, so they cannot contribute; the comparison is void, not
reassuring.) At 17%, a ten-rep block reaches the end with a full window about
16% of the time. The block was, in practice, almost never winnable.

The conflation is the bug. "Not clean" and "not measured" are different facts
and the loop treated them as one. So the block now runs until it has the valid
reps it asked for, re-running a discard rather than spending the slot on it.

Two bounds, because "run until valid" must not become unbounded on a dead
microphone: `MAX_ATTEMPT_FACTOR = 2` caps total attempts, and
`MAX_CONSECUTIVE_DISCARDS = 3` stops early. Both are deliberately loose — at
17%, ten valid reps need about twelve attempts and three straight discards is a
0.5% event, so either bound firing means something is broken rather than
unlucky, and both say so. A block that ends short announces itself, because the
consequence is otherwise *silence*: the ladder declines to evaluate a window it
never got, and an abstention is indistinguishable from shooting that was not
good enough. That is the whole failure being fixed, so it cannot be allowed to
recur one level up.

`Session.summary` was part of the same conflation. `8/10 clean` counted the
discard as a dirty rep, reading as "you missed the bar" when the rep was never
measured — and disagreeing with the ladder, which had judged nine. It now
reports over valid reps and names discards separately:

```
B | 10 reps | best 1.31s, avg 1.31s | 10/10 clean (2 discarded)
```

`ParLadder` itself is unchanged. Refusing to evaluate a short window is right;
it just needed the block to hand it a full one.

What this does **not** fix is the discard rate. Stream priming was eliminated
as the cause — input onset measured 42.7ms on all 20 opens, dead stable, so
the beep is always well inside the recording. The recorded beep level, though,
swings by a factor of 37 between runs (0.060, 0.011, 0.0016 RMS) and once
collapsed 37x mid-run at rep 8 and stayed down. `find_beep_onset` survives
because its prominence test is a ratio rather than a level, but it is running
with nothing like the margin that was there when its thresholds were set. That
is a lead, not a root cause, and 32 instrumented reps failed to reproduce an
actual miss.

## 21. Webcam preview completion is independent of queued frames

The generic desktop preview reads on a QThread and the GUI consumes a
one-frame queue on a timer. Stop cancels further capture and stops the timer
while the worker releases its camera. A native read already in progress can
still return a frame after the stop request.

A synthetic Windows test reproduced the reported stuck Stop state with that
last frame pending. The real Qt finished signal reached the window on the main
thread, and the worker reference was cleared, but the completion branch for a
pending frame skipped restoring the controls. Earlier event-loop tests used
workers that produced no frames and therefore missed this branch. Completion
now stops the timer and restores the controls regardless of whether a final
frame is discarded. Camera release still precedes final window closure.

Completion diagnostics distinguish signal emission from delivery, record
Python and Qt thread identity, and report the pending-frame and control state.
Subsequent Windows hardware validation confirmed successful asynchronous
shutdown, repeated start/stop and deferred closure.

## 22. Optional DirectShow preview format

The Windows GUI preview exposes a backend selector. Its default retains the
shared `Camera` path and existing MSMF behavior. The optional DirectShow path
opens index 0 with width, height, FPS and MJPG supplied together to OpenCV;
it verifies MJPG readback and the first delivered frame's 1920×1080 dimensions.
Failure releases the camera and reports an actionable error. This adapter is
confined to the generic GUI preview: CLI capture defaults and calibration paths
are unchanged. The selector is fixed while a worker is active, including during
asynchronous stop, and becomes available after the worker releases the camera.

The C922 measurement in the engineering audit found 29.97 measured FPS over
30 seconds with that DirectShow format and 1.04 seconds to first frame. This is
a candidate for wider validation, not a claim that every Windows camera offers
MJPG at 1080p. MSMF remains the compatibility option.

## 23. Generic preview settings and delivered format

The preview exposes numeric camera selection, verified device names, a requested
resolution and frame rate, and the backend choice. Native device names whose
OpenCV index is unverified are listed separately and cannot be selected by
enumeration order. Numeric index remains the fallback. All settings are fixed
from worker start through asynchronous camera release, preventing a control
change from being mistaken for an active capture change.

The default preview selection still calls shared `Camera` with its original
defaults. Other requests pass explicit dimensions and FPS to that constructor;
the DirectShow adapter passes the same choices with MJPG at open time and checks
the first delivered size. The worker measures capture FPS from successful reads
over a bounded window, before the GUI's latest-frame queue drops frames. The
GUI reports size from the delivered frame and measured capture FPS, not driver
property claims or timer repaint frequency. These settings affect generic
preview only; no calibration or scoring format is changed.

## 24. GUI-only persistent preview preferences

The desktop shell stores explicit preview settings and window geometry in
`~/.dryfire/gui.json`, separate from the CLI's `config.json`. A strict schema
accepts only numeric camera index 0–99, supported backend, listed resolution
and FPS choices, and bounded window coordinates and size. This reuses the
project's atomic JSON writer. Malformed, unsupported or unreadable preferences
leave the GUI at defaults with a visible warning and do not overwrite the file.
DirectShow preferences are rejected on other platforms. Saved window positions
outside all available screens are ignored.

Save is explicit. Restore Defaults changes controls and window geometry in
memory; Save is needed to replace the stored choices. Both actions are disabled
while capture or asynchronous shutdown owns the camera. The saved camera
selection is a numeric index, so native names with unverified index mappings
are never persisted as if their identity had been established. These settings
do not modify shared capture defaults, calibration or scoring state.

## 25. Read-only GUI diagnostics

Settings diagnostics read capture measurements published by the webcam worker.
It shows package, Python, OpenCV, Qt and NumPy versions; the opened backend;
actual frame dimensions; requested and measured FPS; elapsed time to the first
captured frame; and cumulative read failures. Lifecycle status distinguishes
Idle, Starting, Capturing, Stopping, Closing, Stopped and Failed. The last
session's measurements remain visible after camera release. A bounded in-memory
handler retains the latest 80 GUI INFO or higher log messages. Only allowlisted
backend labels and numeric capture metadata are logged; arbitrary driver
exception text and camera names are excluded. The Qt timer refreshes only while
Settings is selected. Completion snapshots final statistics even
if the page is hidden. No frame contents or log files are stored by the page.

An isolated C922 diagnostic compared the existing MSMF preview format with
DirectShow/MJPEG using readbacks and aggregate grayscale statistics only. Both
produced nearly uniform dark frames even with the camera aimed at a lit room.
This points to a shared camera or scene state rather than a DirectShow-only
rendering effect, but the readbacks do not establish the cause. Exposure, gain,
brightness and automatic exposure remain unchanged until support and behavior
can be verified independently. Subsequent manual checks found normal brightness
in Windows Camera, standalone OpenCV and GUI preview. The earlier darkness is
no longer reproducible and its cause remains unknown. A requested 30 FPS
delivered 15, 24 or 30 FPS depending on lighting and preceding lighting state;
driver or exposure behavior is plausible, but an application defect has not
been established.

Settings diagnostics also provide a general illumination view from frames
already delivered to the GUI preview. It reports mean grayscale brightness on
a 0–255 scale, session peak, absolute change from the previous delivered frame,
and a bounded 120-sample monotonic-time history. Frames larger than 320 pixels
on the longest side are downsampled before analysis. The view uses the existing
one-frame latest-frame queue; it does not add capture work or block the worker.
Six recent capture timestamps and cumulative worker read failures provide
context. These measurements describe overall image illumination; they do not
identify a light source, alter exposure, correct image brightness, or feed the
laser detector, calibration or scoring paths. History resets on preview start
and final read-failure counts remain available after the worker stops.

## 26. Guided setup, preview recovery and GUI preference backup

The Sessions page lists JSON records from the existing `~/.dryfire/sessions`
directory and opens a selected record through `Session.load`. It displays the
saved session summary, rep validity and timing, shot positions, zones, points,
pairing status and notes. Empty folders show an explicit empty state. Malformed
records remain unchanged and produce a visible error with the filename. The
browser reads the existing session schema, including legacy records that omit
optional fields; it does not introduce a new persistence format or edit saved
sessions. Tests redirect the session directory to temporary storage and use
synthetic records.

Home uses the same asynchronous webcam worker and latest-frame queue for
preview and recording. It displays the persistent live image and accepts generic
`InputEvent` records from an injectable source. `InputEventWorker` initializes,
owns and closes that source on a dedicated thread; producers implement
`initialize`, bounded `read_events(timeout)` and `close`. Events cross to the
GUI through a 100-item queue that drops the oldest on overflow, and the GUI
drains at most 25 per timer tick. Empty reads use a stop-aware backoff to avoid
a busy loop. Source failures are reduced to exception type and shown without
driver text. Event timestamps, kind and short detail text appear in a bounded
200-line history with a counter and clear action. Start and Stop share the
existing camera ownership rules; a second capture cannot overlap, Stop returns
to idle only after camera and event-source cleanup, and close follows deferred shutdown. The
default event source is passive; this page does not invoke detector, calibration,
scoring or session-writing services. Synthetic GUI tests validate event display,
history clearing, invalid event rejection, asynchronous stop and control restore.

The first GUI launch shows a setup guide on Home and step-by-step
instructions under Settings. Verified discovery records can be selected
by index; unverified native names remain informational and require a numeric
index. The user confirms setup only after an actual frame reached Qt and the
capture worker has released the camera. Before opening a worker, preview
settings pass through the existing strict GUI preference schema. A failed
capture clears the setup verification state, so a failed session cannot satisfy
the guide. Legacy saved GUI preferences continue to load.

Settings can load an existing named calibration profile using the
shared `calibration_path` and `TargetFrame.load` services. Profile names are
restricted to safe filename characters. The view reports the validated
reference, target, image size, scale, distance and reprojection error. Saving
the loaded record revalidates it with `TargetFrame.from_dict` and uses the
shared atomic JSON writer while preserving the existing calibration schema.
Failed saves leave the previous file intact and report the error. This is
record management only; the GUI does not run camera calibration.

Interactive general-purpose playfield calibration is selected from the existing
Camera preview. The preview preserves aspect ratio and maps click positions
back to source-frame pixels. Users select four corners in top-left, top-right,
bottom-right, bottom-left order. The shared `build_homography` service maps
them to normalized playfield coordinates; non-finite, degenerate and too-small
quadrilaterals are rejected. Mapped corner coordinates are shown before
confirmation. Cancel discards the draft without touching the saved profile;
confirmed drafts use the existing `TargetFrame` schema and atomic profile
writer. Calibration selection never opens another camera, so the preview worker
retains sole camera ownership.

Results uses the saved `Session` model for lifecycle viewing and
summary reporting. Opening a record displays its persisted details and existing
`Session.summary`; Cancel selection clears the current view without altering
the file. These controls do not launch drills or write session data.

Play recording feeds delivered preview frames to the existing `LaserDetector`
and displays completed optical flashes as generic input events. If a validated
`TargetFrame` profile is loaded, pixel coordinates are mapped to printed
playfield inches through its existing homography. The same `WebcamCaptureWorker`
owns the camera; detection consumes its delivered frame in the GUI event loop,
and input event delivery remains on the bounded event-source queue. This path
does not create a second capture or invoke firearm session scoring. The GUI
does not yet provide an arcade timer, game rules, neutral result model or
arcade report; existing `Session`/`ShotRecord` persistence contains training
semantics and is not silently repurposed for game results.

Home includes a general in-memory session clock with explicit
idle, running, paused, finished and cancelled states. Start resets elapsed time
and event count; pause/resume excludes paused duration; finish and cancel freeze
the monotonic elapsed value. A 100 ms Qt timer refreshes presentation without
blocking capture. Generic input events increment the count only while running.
Reset returns to idle, Start after a terminal state begins a fresh run, and
application close stops the timer and cancels an active clock. This lifecycle
does not modify saved `Session` records or implement drills, game rules or
scoring.

Finish and Cancel freeze a plain-text result summary containing terminal
status, monotonic elapsed duration and generic event count. The result remains
visible after the display timer stops and can be copied with the system
clipboard. Reset clears it; starting again clears the old result and begins a
new lifecycle. Cancelled results are explicitly labelled and cannot be
confused with completed results. The existing training `Session.summary` is
not used because its clean-rep wording does not describe generic events.

Built-in target geometry remains available for Home selection and for the
existing scoring path. Target Library uses the artwork editor for imported
reference images and generic shapes; it does not reproduce built-in target
regions as a separate preview. Loading a saved `TargetFrame` still restores
its `image_points` as numbered camera preview references, scaled for display
when delivered frame dimensions differ from the recorded `image_size`.
The persisted calibration format and scoring path are unchanged.

The Preferences page exports only validated saved GUI settings. Import checks
the same schema and rejects a DirectShow backend on non-Windows hosts before
using the existing same-directory atomic JSON writer. A malformed file or
failed write does not change the active `gui.json` or on-screen selection.
Import and export stay disabled while capture owns the worker. No CLI settings,
shared capture defaults, calibration or scoring state is included.

The GUI configuration flow starts at Home, which shows capture state, loaded
calibration profile and delivered-format compatibility together. Settings holds
calibration profile management, independent reference-grid verification and
capture diagnostics. Target Library holds the reusable artwork editor.
Calibration point selection uses the existing Home preview and returns to
Settings after recording or cancellation. Home, Play and Settings scroll when
space is limited. The camera worker, saved `TargetFrame` and geometry mapping
service remain shared across the workflow.


### P3 artwork editor acceptance and boundaries

`artwork_editor.ArtworkEditor` is the production `QWidget` mounted once in
Target Library. `tools/artwork_editor_prototype.py` launches that same class for
development and regression tests; it contains no second editor implementation.
The 70/30 Graphics View and properties split has local toolbar and properties
scrolling, with no Target Library page scroll. Reference visibility, fit, zoom,
pan and opacity (0-100% in 5% steps) are editor-only view controls. The source
image file is never altered by geometry or preset edits. Undo/redo covers
geometry, grouping, cutouts, visibility, locking and area metadata; saving
writes schema 3, while schema 1 and 2 remain readable. Measurement endpoints
and pixel spans stay in source-image coordinates and do not establish a physical
print scale.

Home refreshes imported preset choices after editor create, save, duplicate or
delete. It retains an available active choice and falls back to a built-in target
when that choice is deleted. Calibration profile management and point-selection
entry controls live in Settings; Home and Play keep their shared camera preview
and acquisition lifecycle. The editor does not acquire a camera.

The Windows native access violation investigation found that rebuilding the
Objects/Layers tree synchronously from `QTreeWidget.itemChanged` could delete
the clicked C++ item before its mouse event returned. A Qt single-shot callback
bound to the editor defers rebuilding; stale object keys are checked before the
edit is applied. This lifetime protection remains in the shared widget.
Offscreen mouse and keyboard checks covered drawing, selection, movement,
resizing, rotation, grouping, cutouts, layer controls, undo/redo and save/reload.
Manual acceptance drove the polygon, handle, selection and layer fixes. The
integrated 1200x850 and 1920x1080 captures were inspected for duplicate widgets,
overlap and page scrolling. Focused artwork, geometry, editor and MainWindow
checks passed (162 tests); the integrated overlapping-layer mouse regression
passed 12 separate faulthandler-enabled subprocesses with normal exits.
These synthetic checks do not constitute camera or print hardware validation.

Outstanding work: verify dimensions against the actual printed artwork;
develop general-purpose geometric registration from image to live camera;
define intentional overlap resolution and separate game configurations that
reference persistent area IDs and may override default arcade points. Windows
camera identity still cannot always be mapped reliably to an OpenCV index before
capture. Qt Multimedia capture feasibility and Raspberry Pi hardware behavior
remain deferred investigations. No live camera registration, scoring or game
execution is implied by the artwork editor.

### Dimensioned raster artwork presets

Train run replay stores hit positions in primary-zone-centered printed inches.
The Results replay converts those coordinates back to source artwork pixels
using the saved run scale and the same primary zone used by scoring. Each new
run stores its validated artwork preset snapshot so later Target Library edits
do not move historical shot markers. Observed misses keep their measured target
coordinates and can render outside the target outline; expected shots with no
detected location are explicitly marked location-unknown and are not plotted.

The Target Library artwork editor accepts PNG, JPEG, BMP and GIF reference
drawings. The canvas keeps source pixel coordinates through zoom and pan.
Source validation rejects invalid dimensions, sources above 40 megapixels and
files above 100 MB. The operator selects two image endpoints for each measured
pixel span. The operator types a physical dimension
with an explicit imperial or metric unit, reviews it, and confirms each retained
measurement. Editing either the text or span clears its confirmation.

`artwork.py` parses decimal and fractional lengths to millimetres. It accepts
mm, cm, m, in and ft, and rejects unitless, nonpositive or malformed values.
A scaled preset requires confirmed horizontal and vertical spans whose derived
millimetres-per-pixel values agree within 2%. This is a consistency check, not
a claim that the drawing is orthographic or printed at actual size. The operator
can mark a drawing "not to scale"; confirmed physical dimensions are retained
without assigning a global image scale.

Presets are versioned JSON under `~/.dryfire/artwork-presets`, written with the
existing atomic JSON helper. They contain a name, absolute local source path,
SHA-256 fingerprint, decoded image size, scale mode and reviewed measurements.
Schema 2 also stores selected measurement endpoints and generic rectangle,
circle and polygon vertices in source-image pixels. Schema-1 presets remain
readable. When a schema-1 preset has the standalone prototype's companion
endpoint JSON with a matching image fingerprint and dimensions, loading imports
the endpoints; the next save writes them into the current schema and removes the companion.
Schema 3 adds stable area IDs, descriptive names, default arcade point values,
group IDs and shape rotation. Schema-1 and schema-2 files remain readable and
are upgraded only when saved. Duplicating a preset assigns fresh area and group
IDs while preserving names, points and compound parent relationships. Future
game rules may reference an area ID and override its point value in their own
configuration; artwork presets contain only defaults.
Each area also records visibility and locking; older schema-3 objects default
to visible and unlocked. The Objects/Layers tree presents group and cutout
relationships and selects individual overlapping areas. Only selected, unlocked
areas show handles. Visibility and locking are undoable preset edits.
Artwork geometry stays in pixels even for drawings marked not to scale, so it
does not assign a physical size or enter the scoring pipeline.
The shared editor canvas maps mouse positions through the Graphics View transform
before recording points. Polygon vertices and connecting lines appear during
drawing; C or Enter closes a valid polygon and Escape cancels it. Shape and
vertex drags use movable Graphics View items, then record the resulting source
coordinates as undoable edits. Pan is an explicit mode. Reference opacity is
restricted to 5% steps, including mouse and keyboard changes.
The contextual panel edits image-pixel bounds and shape metadata. Group movement
and rotation preserve relative centers; compound cutout children are subtracted
from their parent's displayed path. Every applied edit is an undo command.
Layer checkbox changes defer the tree rebuild until after Qt finishes the
item-change event. Clearing `QTreeWidget` inside that callback can destroy the
clicked native item while Qt still uses it and caused an intermittent Windows
access violation in the offscreen interaction test.
Users can create, load, edit, duplicate and delete presets; deletion keeps the source
image. Missing or changed sources require locating the image and reconfirming
measurements before saving. These presets are independent of camera calibration,
target scoring and GUI preferences. No OCR, SVG or PDF interpretation is used.

### Home setup and Play workflow

Home owns setup: one active Target selection, one camera selection, camera
Start/Stop and Refresh, calibration readiness, and display zoom, pan and reset.
Play owns recording Start/Stop, general session controls, event count, clock,
result summary and history. One camera worker and latest-frame queue serve both
pages. One `CalibrationPreview` widget moves between page hosts on navigation;
its frame, view state, markers and source-coordinate click mapping survive the
move. Navigation does not restart capture, change selections, stop recording or
reset the session. Recording starts after a delivered frame has been checked on
Home and reuses the running worker. Built-in target definitions and imported
artwork remain distinct. Target Library edits local artwork geometry and
reviewed measurements without creating camera calibration or entering scoring.

Six named destinations—Home, Play, Target Library, Game Library, Results and
Settings—use a horizontal top navigation bar. The selected page is highlighted;
the bar scrolls horizontally at reduced widths. Home keeps its active Target
selector, short camera and calibration readiness messages, camera selector,
Refresh and camera Start/Stop immediately above the live preview. Play places
recording and general session controls around the same preview widget. A
separate large Target preview is not shown on Home.
Numeric camera index remains under advanced Settings and discovery identity
details appear with Settings diagnostics. Home uses one camera dropdown and
shows its selected name beside camera status. The live preview
receives spare vertical space on either page. Home has no nested details scroll;
session history scrolls on Play at reduced sizes. Both pages fit normal window
sizes without unnecessary outer scrolling.

The compact preview toolbar provides Zoom +, Zoom -, Pan and Reset. Pan is an
explicit mode: left-button dragging moves the displayed crop; outside Pan mode,
left clicks retain their source-coordinate point-selection behavior. The mouse
wheel also zooms. Dragging
uses global pointer movement and the displayed crop size, so widget relayout
and letterboxing do not skew the pan distance. The view
clips a region of the already delivered frame and maps left clicks back through
that region to original source-frame pixels. Live capture dimensions, saved
calibration points, markers and scoring geometry retain their source coordinates.
Reset restores the full frame; zoom and pan persist while new frames arrive in
the same preview session and across Home/Play navigation. These view controls
do not request a new camera format
or change acquisition, calibration or detection behavior.

Home shows separate camera readiness, library geometry and calibration status.
Saved camera preferences confirm the chosen preview options, not geometric
calibration. Capture and delivery measurements remain in Settings diagnostics.
The point-selection entry buttons for playfield corners and independent
reference verification are in Settings. Their handlers require an
active camera frame; verification also requires a compatible loaded calibration.
They then navigate to Home to receive source-frame clicks. Home has no entry
control or handler that starts either selection workflow, so point selection
cannot currently be initiated there. The inactive cancel control and selection
instructions remain hidden during normal setup.

Only names with a verified index mapping are selectable. Duplicate names receive
numbered labels and retain separate stable IDs. Refresh does not interrupt
capture. A saved named selection survives only while its index, display name
and stable ID match; a missing or changed mapping blocks preview start until
the operator chooses again. Home then shows the live image, and after stopping
preview the operator can confirm the image and save camera preferences while
preview remains active. Saving other settings does not confirm an unseen image.
Numeric fallback preferences restore the chosen index and options, but require
a fresh live-image check after each startup because the index cannot prove
which device opened. The numeric index override remains under advanced Settings
for cameras without verified mapping. Windows
SetupAPI provides friendly names and stable interface paths, but its interface
order does not reliably match OpenCV MSMF or DirectShow numeric indexes. Neither
capture backend exposes the opened SetupAPI path through this pipeline, so a
Windows name is diagnostic information, never a verified dropdown mapping.
Automatic named-device identification is an outstanding architectural
limitation: mapping Windows native identity to OpenCV index requires a capture
interface that opens by stable device identifier. A changed device at the same
index cannot be detected before capture with the current pipeline.
Saved camera preferences do not establish geometric calibration. Target and camera
selection now share `gui.json` with preview options and setup confirmation.
Existing `reference-choice.json` and `camera-choice.json` values migrate when
their unified fields are absent. Those legacy files, artwork, calibration and
saved sessions remain untouched.

Target Library hosts one reusable artwork editor widget in a 70/30 canvas and
properties split. Its standalone launcher hosts that same widget for development
and tests. The Target Library page has no outer scroll; its toolbar and properties
panel scroll locally when space is limited. Preset changes refresh Home while
preserving an available active selection. Settings owns calibration profile
management, advanced camera options, preference backup and restore, capture
diagnostics and independent geometry verification. Game Library describes the
currently available general session. Results browses saved sessions. The Home layout scrolls in
reduced windows. The existing camera defaults and opt-in diagnostics remain.

Future general-purpose arcade games require explicit game definitions and
rules, timer and state transitions, a neutral event/result schema and reports
separate from firearm training records. Each game must define how targets and
generic input events map to actions, and how runs start, pause and end. The
current general session remains an in-memory clock and event count; it does
not imply game scoring or saved arcade results.

### Opt-in camera preview measurements

Set `OPENDRYFIRE_PREVIEW_DIAGNOSTICS=1` before launching the GUI to collect
bounded, in-memory aggregates for each preview session. Settings diagnostics
separates idle preview from active optical event recording. It reports captured
and displayed FPS, arrival and display intervals, time spent preparing Qt
pixmaps, total GUI frame handling time, actual preview paint duration and
paint/resize event counts, queue replacements, failed reads, camera
open/release counts, and
state transitions. Only state changes are logged; no frame contents or per-frame
measurements are written to disk. Without the setting, frame timing and paint
counting are disabled. This is an investigation aid, not a capture-rate target.

Delivered dimensions come from frames. The initial format check is the camera
service's startup verification when available. The GUI still opens the camera
by numeric index, so a name verified during discovery does not prove hardware
identity at open; Settings diagnostics explicitly labels runtime identity unverified.
GUI preparation timing includes conversion and scaling but excludes the later
Qt paint event. Queue replacements count frames overwritten before display;
failed reads count calls that returned no frame. Neither number alone proves a
driver fault. Compare the two phases on the same camera and requested format
before changing capture or repaint behavior.

## P4 generic artwork game infrastructure

The existing `artwork.ArtworkPreset` owns the imported image, reviewed reference
measurements, source-pixel geometry and persistent area identifiers. Physical
print size belongs to a `game_config.GameConfig`, so one artwork preset can be
used at several proportional print sizes without changing any object ID or
reference endpoint. `PrintSize.proportional` derives printed height from an
explicit unit-bearing width and the image aspect ratio. The two persisted
physical dimensions are checked against that ratio within 0.01%; this bound is
larger than the rounding error from storing the derived height to six
significant digits. It is not a printer calibration or a camera registration.
Display zoom and camera coordinates do not enter this calculation.

`game_config.py` provides versioned JSON validation and CRUD under a
separate `games` directory. Configurations reference artwork by preset name
and objectives by persistent area ID. Stage and objective order, point overrides,
explicit overlap policy, optional round duration, repeat delay and marker
retention are configuration metadata. Loading a deleted image or area reports
a concrete missing-reference problem; the game file remains available for
repair. The reusable `GameEditor` QWidget presents these options in Game
Library. New and duplicate reject existing names; save and delete require
confirmation. Artwork preset files and original images are not modified.

`generic_session.py` owns a monotonic, independently testable idle/running/
waiting/stopped lifecycle. A duration closes a round; a repeat delay schedules
the next round. Synthetic events increment the active round only. Temporary
UI state is separate from immutable, versioned round and session records.
Records use their own `generic-sessions` directory and atomic JSON writes,
separate from firearm training `session.Session`. Results lists, opens,
deletes with confirmation and exports generic records to CSV, reporting bad
records without altering them. Game Library contains lifecycle controls to
preserve the accepted Play layout and shared camera ownership. Synthetic event
injection remains a programmatic test hook and a development-only harness; the
production interface has no event injection button.
No configuration objective or overlap policy is executed against live events;
there is no camera alignment, live scoring or game execution engine.

Focused service and GUI checkpoints use temporary artwork, game and record
stores and neutral geometry. The existing Home, Play, Target Library and
Settings paths retain their original capture and editor ownership. Further
manual review should exercise actual print output, objective reordering,
missing-reference repair and larger histories on supported desktop platforms.

### Batch 1 acceptance corrections

Objective point metadata is held on each Objects tree item under its persistent
area ID. `None` means inherit the current artwork default; an integer means an
explicit game override, even if it equals the default. The displayed spin box
is a view of that metadata and can be recreated after Qt moves a row. Dragging
reorders objective IDs and load restores that order; duplication and save keep
both order and inherited/overridden values. The offscreen Qt drag-enter,
drag-move and drop regression covers distinct values and save/reload.

The normal Game Library offers a generic start/stop/reset lifecycle, with event
input clearly marked pending. `tools/generic_session_harness.py` and automated
tests retain synthetic event injection without placing it in the production
interface. Results uses full-page Generic and Training tabs. The Generic tab
expands session history and a selected-session summary/round table with window
size; inspection, confirmed deletion and CSV export remain available.

### Ordered stage configuration (game schema 2)

Game configurations now store an ordered `stages` array. Each stage and each
objective entry has a UUID that persists through reordering, moving between
stages, save and reload. Duplicating a stage, entry or entire game assigns new
IDs to the copies while preserving area references and point overrides.
Repeated references to one artwork area are permitted; source geometry remains
in its single artwork preset. Entry `points: null` inherits the artwork default,
while an integer is an explicit override.

A stage records its completion rule as Any One, All, Any N or Ordered. Any N
requires a positive count no greater than that stage's entry count. These are
configuration rules only; the generic session lifecycle does not execute them.
Schema-1 flat files load into one deterministic-ID stage. The original entry
order, optional point overrides, print size, overlap policy, timing and marker
preferences remain unchanged in memory. Reading does not rewrite the file;
explicit save writes schema 2. Legacy `ordered=true` maps to an Ordered stage,
and `ordered=false` maps to Any One without claiming an unimplemented rule.

Game Library shows stage boundaries and rule metadata in a hierarchical Qt
item view. Native drag/drop events reorder stages and entries and move entries
between stages. Point data lives with entry IDs, so recreating cell widgets
during a move cannot lose inherited defaults or overrides. Move Up/Down also
crosses a stage boundary for entries. Add, rename, duplicate and delete stage
controls and add, duplicate and remove entry controls edit the same model.
Offscreen Qt drag-enter/move/drop tests cover moves after selection changes,
duplication and reload. Desktop pointer dragging remains a manual acceptance
check. Results and camera behavior are unchanged.

### Game Library drag and empty-stage acceptance corrections

The stage tree owns its editable item hierarchy until save; the persisted
`GameConfig` is unchanged during a drag. An accepted drop transfers the same
`QTreeWidgetItem` exactly once and then recreates its point-value widget from
item metadata. Qt's default `QAbstractItemView.startDrag` can remove source
rows after `MoveAction` returns; that second removal explains why physical
pointer dragging could make an entry disappear even though isolated drop-event
tests passed. `StageTree.startDrag` now starts `QDrag` directly, so its
`dropEvent` is the only removal/insert path. Invalid targets and cancelled
drags leave the tree unchanged. An entry can only be a direct child of a stage.
Stage and entry IDs, area references and point overrides stay on the item.

Editing may temporarily have zero stages. Removing the final stage shows an
Add Stage empty state and does not recreate a stage. Validation still rejects
save until at least one stage exists, leaving the previous saved configuration
untouched. Rule help describes Any One, All, Any N and Ordered as metadata.
Stages are objective configuration; rounds are timed session records. Repeated
references have distinct entry IDs, but how one observed event would satisfy
multiple references is deliberately undefined until rule execution is designed.
No live stage execution is introduced here.

### Cross-stage drag and window placement

The direct `QDrag` path remains the sole source of tree item transfer. A drag
keeps its original source item until completion, even if Qt changes the current
tree row while the pointer crosses a stage. For entries, empty viewport space
after a stage header resolves to that stage; otherwise it could resolve to no
item and append the entry to its old stage. Accepted drops transfer the same
item once. Rejected and cancelled drops do not remove it. Area to Add, its
selector and Add Entry share a compact row at both accepted window sizes.

MainWindow checks its native frame after showing, when decoration margins are
available. It chooses the available rectangle on the most-overlapped screen,
reduces an oversized frame if necessary and moves only frames outside that
rectangle. Qt reports these rectangles in logical coordinates, so display
scaling and taskbar reservations remain with the platform. GUI preferences
retain maximized state and the normal window geometry; older preferences
default to a normal window. Valid onscreen positions and sizes are preserved.

## P6A. Qt Multimedia camera feasibility gate

The accepted production camera path remains `WebcamCaptureWorker` plus
`camera.Camera` or `DirectShowPreviewCamera`. Its single-slot queue passes owned
NumPy BGR frames to the shared Home/Play preview and diagnostics. Windows
`devices.list_devices()` supplies native descriptions and stable interface IDs,
but cannot prove a SetupAPI enumeration position is an OpenCV index. Any future
Qt backend must select by `QCameraDevice.id()`, never by list position or name,
and must preserve the same downstream BGR frame contract. Qt Multimedia creates
camera, capture session and sink objects in the Qt main thread in this probe;
cross-thread transfer and production ownership remain unproven.

`tools/qt_multimedia_probe.py` is an isolated experiment using Addons,
Essentials and Shiboken 6.12.1. It enumerates `QMediaDevices`, selects an exact
device ID, starts `QCamera` through `QMediaCaptureSession` and `QVideoSink`,
converts `QVideoFrame.toImage()` to a copied BGR array, and keeps only the latest
frame for display. The raw device ID is never written to diagnostics; a hash is
used to compare runs. A device absent from enumeration is rejected. The C270
was seen by Qt and Windows SetupAPI, while the C922 was unavailable. Qt exposed
the C270 description and 312 camera format records across 19 sizes, 5-30 fps,
and YUYV, NV12 and JPEG formats. It did not expose a separate manufacturer
field. The hashed ID was stable in repeated processes. The Qt default loaded
`ffmpegmediaplugin.dll`; `QT_MEDIA_BACKEND=windows` loaded
`windowsmediaplugin.dll`. Both delivered frames on this C270.

| C270 request and path | First frame | First display | Capture FPS | BGR conversion mean | Process CPU / elapsed | Working set start → end |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 640×480/30 Qt native, first 4.3 s cycle | 524 ms | 730 ms | 29.5 | 3.29 ms | 0.69 / 4.28 s | 70.5 → 118.7 MB |
| 640×480/30 OpenCV DirectShow/MJPG, 6.0 s | 1727 ms | 1730 ms | about 30 after first frame | not applicable | 1.11 / 6.03 s | 65.8 → 102.3 MB |
| 1280×720/30 Qt native, 4.3 s | 1133 ms | 1332 ms | 29.8 | 4.82 ms | 0.92 / 4.27 s | 70.3 → 133.6 MB |
| 1280×720/30 OpenCV DirectShow/MJPG, 6.0 s | 1640 ms | 1644 ms | about 30 after first frame | not applicable | 2.11 / 6.01 s | 66.1 → 117.3 MB |

These are small, separate subprocess runs rather than controlled statistical
samples. Qt's timer displayed 71 of 104 captured 640×480 frames in the first
native cycle; the OpenCV loop displayed each of 129 captured frames after its
later first frame. The paths have different preview scheduling, so CPU and
display counts are indicative, not proof of a better backend. First-frame Qt
conversion reached 206 ms in the native cycle; later-cycle maximum was 6.3 ms.
Qt start/stop repeated twice in one process with `QCamera.isActive()` false
after each stop. Physical disconnect and switch between different cameras were
not testable. The sandbox hid all cameras from Qt enumeration; hardware runs
required a separate unsandboxed subprocess and were checked for normal exit.

**P6B gate: hold.** One C270 cannot establish duplicate-device behavior,
disconnect recovery, switching between the C270 and C922, or stable production
Home/Play ownership. Display cadence and higher working-set use need direct
desktop review. No Qt camera code, backend choice or dependency was added to
production; OpenCV defaults and saved preferences remain unchanged. The Addons
6.12.1 Windows wheel is 40.5 MB. Qt for Python offers LGPLv3/GPL/commercial
licensing and a distribution would require review of the applicable Qt module,
FFmpeg and plugin notices and LGPL replacement rights. Its ARM64 Linux wheel
requires glibc 2.39; current Raspberry Pi OS Trixie uses Debian 13 (glibc
2.41), while legacy Bookworm (glibc 2.36) cannot use that wheel. Pi camera
enumeration, GStreamer/FFmpeg backend availability and hardware performance
remain untested. Linux ARM64 uses the existing OpenCV capture path with its
native V4L2 backend and numeric node discovery. CSI sensors are usable only when the
OS exposes a V4L2 node OpenCV can open; Picamera2/libcamera integration is
not present. ARM64 CI covers locked dependency installation and synthetic
regressions. Physical Raspberry Pi camera, audio, performance and full-session
qualification remain open. Installation and hardware checks are in
`docs/RASPBERRY_PI.md`.

To repeat the isolated Windows probe without touching the production virtual
environment or lockfile:

```powershell
.\.venv\Scripts\python.exe -m venv .qtmm-env
.\.qtmm-env\Scripts\python.exe -m pip install PySide6-Addons==6.12.1 PySide6-Essentials==6.12.1 shiboken6==6.12.1 numpy==2.5.2 opencv-python==5.0.0.93
.\.qtmm-env\Scripts\python.exe -X faulthandler -m unittest discover -s tools -p test_qt_multimedia_probe.py -v
.\.qtmm-env\Scripts\python.exe -X faulthandler tools\qt_multimedia_probe.py enumerate
.\.qtmm-env\Scripts\python.exe -X faulthandler tools\qt_multimedia_probe.py qt --id-hash YOUR_HASH --width 640 --height 480 --fps 30 --seconds 6 --cycles 2
```

Run the hardware commands from a normal Windows desktop session with camera
permission. Use `QT_MEDIA_BACKEND=windows` in that process to test the native
plugin; leaving it unset tests the Qt default. The probe records no images or
raw device IDs. It never writes application preferences.

### P6A continuation: two-camera hardware gate

The follow-up probe saw both `Logi C270 HD WebCam` and `Logitech C922 Pro Stream
Webcam`. Their hashed native IDs stayed stable across processes, C922 unplug and
reconnect, and moving the C922 to a rear USB port. Qt advertised 312 C270 and
338 C922 formats. The OpenCV DirectShow indices were 0 for C922 and 1 for C270
when both were connected, but the C270 became index 0 when the C922 was removed.
The Qt ID therefore must remain separate from OpenCV index selection. Missing
Qt IDs fail explicitly. In-process C270/C922 switching and repeated starts and
stops returned inactive cameras and normal subprocess exits. A physical C922
unplug during FFmpeg preview emitted a device-removed notification and camera
error, then stopped normally.

`tools/qt_multimedia_benchmark.py` compares each backend with a 33 ms render
timer and a one-frame replaceable buffer. Sustained 60-second runs at C270
640x480 and 1280x720 and C922 1280x720 and 1920x1080 delivered approximately
30 capture fps on both Qt plugins and OpenCV DirectShow/MJPG when the C922 used
a rear USB port. The shared renderer displayed approximately 21 fps, replacing
about 510-535 frames per minute. Thus capture throughput and preview cadence
are distinct measurements; neither backend is shown to improve display rate.
Qt NV12 conversion cost about 5.3-5.5 ms at 1280x720 and 10.3 ms at 1920x1080.
Qt YUYV conversion cost about 2.6 ms at 640x480. Working set stabilized after
startup, release took roughly 0.25-0.41 seconds, and all required rear-port
benchmark processes exited normally. The native Windows plugin is deprecated;
FFmpeg remains the Qt default in the isolated probe.

The front USB connection was materially unstable: the C922 delivered about
12.5 fps through OpenCV at 1920x1080 and about 8 fps through Qt FFmpeg NV12;
some JPEG frames could not be decoded. A wrong OpenCV index also delivered an
unexpected size/format, so the benchmark now rejects format mismatch rather
than treating such output as a valid comparison. The rear-port improvement
identifies a connection-sensitive failure, but a production backend must still
prove resource ownership and recovery under the accepted Home/Play lifecycle.
**P6B remains gated.** No production backend, dependency, default or camera
preference changes follow from this experiment. The existing OpenCV path and
saved camera selection remain intact. See the engineering audit for measured
per-format results and remaining Windows acceptance work.

### P6B optional Qt FFmpeg acquisition

P6B implements the previously gated optional path after acceptance of the P6A
measurements and native identification. OpenCV remains the default. A separate
Qt camera source implements the preview worker's one-frame owned NumPy BGR
contract on the GUI thread, where Qt creates and releases `QCamera`, capture
session and video sink. The existing Home/Play preview, diagnostics and
start/stop controls consume that contract. Settings enumerates native Qt camera
descriptions; selection persists the exact encoded `QCameraDevice.id()` plus
the existing requested resolution and frame rate. A missing ID or unsupported
format fails explicitly. Delivered frame size, pixel format and image conversion
are checked before a copied frame enters the buffer. The FFmpeg Qt plugin is
selected for this path; native Windows plugin qualification remains deferred.
Physical Windows Home/Play acceptance remains outstanding.
# Coordinate frame validation scope

The IDPA fifth-click translation is validated for full-size 1:1 targets.
Scaled-target alignment validation is deferred; existing scaled-target
behavior and tests remain unchanged.

### Physical IDPA overlay acceptance record

On 2026-12-30, the corrected disposable 1:1 customized IDPA preset was
recalibrated through the desktop camera workflow. The operator observed the
projected overlay on the physical target after enabling Show Overlay. The
local, untracked `overlay-acceptance.log` records a delivered 1280x720 camera
frame, all five accepted preview clicks, transition to READY, and the checkbox
and controller both changing to enabled. It is local acceptance evidence, not a
distributed repository artifact. This records one successful reproduction;
it does not establish that the earlier intermittent visibility failure is
resolved. The remaining small visual discrepancies were not used to change
projection or scoring geometry.

Manual overlay adjustment controls and further calibration precision
enhancements are deferred to a next release. The current calibration preview
uses a partially transparent open-center crosshair, exits Pan mode on Relock,
and retains camera-pixel click mapping through preview zoom and pan.

Experimental automatic lock acquisition and its integration with the training
workflow are deferred. Current locks still require the existing manual
calibration workflow and target compatibility checks.

### Operator-reported manual acceptance (2026-12-31)

The operator reports these 12 physical acceptance results as PASS:

1. Width/Height labels follow selected units.
2. Dimensions convert correctly between px, in and mm.
3. Resizing retains selected units.
4. Repeated resizing does not enlarge geometry.
5. Center offset X/Y labels and values convert correctly.
6. Repositioning retains units and refreshes offsets.
7. Current offset report displays selected units.
8. Repeated repositioning does not move geometry further.
9. Save and reopen preserve corrected geometry.
10. Relock automatically deselects Pan.
11. Transparent, open-center crosshair appears before first click.
12. Physical IDPA overlay displays and remains stable during zooming and panning.

These are operator-reported physical acceptance results, distinct from
synthetic automated tests. The 2026-12-30 record documents one successful
physical overlay reproduction, but the earlier intermittent overlay visibility
failure remains unresolved; this passing run does not establish that the
intermittent failure is fixed.

### Session progression and diagnostic acceptance follow-up

The operator reports that the session-progression correction was verified
during later physical acceptance. The diagnostic build also reported matching
event identifiers at classification, finalization, and persistence for the
events it logged. These reports confirm event tracing and progression behavior
for the observed runs; they do not establish that every camera event was
detected or recorded.

The later seven-session evidence index records the operator's session 01
statement that event 1 should score -3; its lifecycle excerpt instead records
`miss / -5`, while events 2 and 3 are accepted. This confirms a reported
classification discrepancy, not the correct physical classification. Session
02 follows five accepted re-lock calibration clicks; the operator reports
scoring correct and the overlay oversized. That overlay symptom remains
unresolved. Sessions 06 and 07 contain two and one logged events respectively;
the operator reports two misses not recorded but shown in the final paired
runs. The supplied excerpts do not independently establish expected event
counts or which run contained the reported events. The lifecycle diagnostics
show matching IDs for events that reached logging, but cannot establish whether
unlogged detections were missed, filtered, or lost later. Preserve the supplied
acceptance evidence and runtime logs for follow-up.

Test-isolation incident: the disposable test home unexpectedly contained a
`Malwarebytes\Logs\MBAMSI.log` file. The test directory was therefore not
exclusive to pytest artifacts. Cleanup was attempted before this was
recognized; whether that Malwarebytes log was removed with the temporary
directory could not be confirmed. Future cleanup must inspect the entire
disposable home and preserve files created by host software.

### Source handover and latest regression record

The stale-marker correction clears prior result rows and hit/miss/shot marker
lists together when a new drill starts, before its delay begins. Persisted
session history is preserved. The transition regression reproduces the stale
marker state before the correction and verifies the cleared UI state and
unchanged saved history afterward.

The opt-in event lifecycle diagnostics are enabled only when
`OPENDRYFIRE_EVENT_DIAGNOSTICS=1` is set before controller creation. They are
disabled by default. When enabled, `opendryfire.simple_train` emits INFO log
records for classified, finalized and persisted events, carrying a session
event ID and available pixel/target coordinates, zone, points, acceptance and
reason fields. Capture the process log from stderr (for example, PowerShell
`2>&1 | Tee-Object -FilePath <log>`). Logging is event-triggered; it adds no
per-frame file writes and does not change the persisted session schema.

Latest isolated regression after the marker correction: **433 passed, 2
symlink-capability skips, 13 dependency warnings, 0 failed**. The two skips
reflect host inability to create symlinks. The original profile inventory held
at 13 files with no SHA-256 changes. This is synthetic/software verification;
it does not complete physical acceptance or resolve the outstanding operator
observations above.

### Windows dependency and redistribution review (2027-01-01)

The Windows dependency review advances OpenCV to `5.1.0.95` on non-Darwin
platforms and retains `5.0.0.93` on Darwin, whose published wheel supports
older macOS versions. OpenCV's wheel maintainers report the 5.0.0.93 bundle
included FFmpeg 8.1.1 and confirmed five FFmpeg CVEs are fixed in FFmpeg 9;
the separate CVE-2026-8461 is fixed in FFmpeg 8.1.2 and is also covered by
FFmpeg 9. The 5.1.0.95 wheel publishes FFmpeg 9.0.2. The Darwin wheel remains
on FFmpeg 8.1.1 and its advisory exposure is an unresolved platform-specific
security item. The generated lock has both marker-specific versions and passed
`uv lock --check`, frozen sync, and `uv pip check`. The installed
Python packages passed `pip-audit 2.9.0 --local --skip-editable --strict` with
no known Python-package vulnerabilities. The requirements-file audit mode
could not run on this Windows host because pip attempted to build a CFFI source
distribution without MSVC; the installed-environment scan completed.
The synchronized wheels' native version resources identify the Qt Multimedia
FFmpeg DLL set as FFmpeg 9.0.2; OpenCV 5.1.0.95 exposes its prebuilt FFmpeg
video I/O component. No distribution bundle was generated or inventoried.

The GUI dependency remains PySide6/Qt 6.12.1. Qt's official advisories list
CVE-2026-124632 (font information disclosure) and CVE-2026-124650 (font-load
stack overflow) as affecting 6.12.1. Qt's release plan targets the 6.12.2 fix
for January 14, after this review date. The Python package scan does not
cover embedded Qt/FFmpeg native code. The project owner has temporarily
accepted these two font CVEs for the Windows x64 release under the exposure
assumptions and mitigation in
[`RELEASE_SECURITY_NOTICE.md`](RELEASE_SECURITY_NOTICE.md). The planned update
is to a verified compatible fixed PySide release, followed by a fresh Python
and native-component scan. Other security findings and redistribution gates
remain in force.

The Windows offscreen CI command now includes
`test_gui_artwork_integration.py` with the existing GUI test file. The
Target Library integration file passed locally (15 passed); the complete
isolated Windows suite passed (433 passed, 2 symlink-capability skips,
13 existing NumPy/sounddevice deprecation warnings). CLI help, plan and targets
checks also passed. Validation ran on a 64-bit Windows 10 Pro host; CI's
Windows job uses Windows Server 2022. Windows 11 was not separately tested.
Hashes for all 13 original profile files matched before and after. This
Windows-only checkpoint predates Raspberry Pi 5 support. Current ARM64 CI
and hardware qualification status are recorded in the
platform support changes and `docs/RASPBERRY_PI.md`.

The complete package-level and native redistribution inventory is in
[`THIRD_PARTY_REDISTRIBUTION.md`](THIRD_PARTY_REDISTRIBUTION.md). The source
license is Apache-2.0; Qt's LGPL/GPL/commercial terms and the licenses of the
actual collected native libraries require artifact-specific review. No bundle
was built in this work. The PyInstaller packaging-only branch at
`66281d8f4c5d3617cef8012a318a5ea36777a216` is based on `34bbdc5`, not on this
source checkpoint. Its entry wrappers and packaging recipe can be carried
forward, but only onto the current source with a newly resolved lock, fresh
clean-tree build, new native inventory, and license/security reconciliation.
No old application binaries are valid evidence for this checkpoint.
