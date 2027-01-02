# opendryfire

[![tests](https://github.com/aysark/opendryfire/actions/workflows/tests.yml/badge.svg)](https://github.com/aysark/opendryfire/actions/workflows/tests.yml)

Scores laser dry fire from a webcam and times it from the microphone. Any
firing-pin laser cartridge, no proprietary hardware, no subscription.

<p align="center">
  <img src="docs/media/irl-demo.gif" width="49%" alt="A dry fire session: scaled target on a stand, camera on a stand off to one side, shooter presenting a pistol with a laser cartridge">
  <img src="docs/media/f15-demo.gif" width="49%" alt="The live drill overlay: scoring zones drawn on the target, shot markers, and a rectified plan view of the group beside it">
</p>

Point a camera at a target, put a laser cartridge in your **unloaded** pistol,
and it records where each shot landed and how long the draw took. It understands
**scaled targets**: a 1/5-scale target at 9 feet reports groups in
15-yard-equivalent inches, so numbers from your basement compare to the range.

## Safety

**This scores dry fire. It does not make dry fire safe.** Nothing in this
program verifies that a firearm is unloaded, and no feature should be read as if
it does. That is entirely on you, every single time.

**The four rules:**

1. Treat every firearm as if it is loaded.
2. Never let the muzzle cover anything you are not willing to destroy.
3. Keep your finger off the trigger until your sights are on target and you have
   decided to fire.
4. Be sure of your target and what is beyond it.

**For a dry fire session, additionally:**

- **All live ammunition leaves the room** â€” not the bench, the room. Magazines
  too.
- **Verify the chamber visually *and* physically.** Look, then feel with a
  finger.
- **Aim at a real backstop:** a concrete wall, a full bookcase, an exterior wall
  with nothing behind it. Something that would actually stop a round.
- **The reload after practice is where negligent discharges happen**, not during
  it. Announce to yourself out loud that the session is over before ammunition
  comes back in the room.
- Never point the muzzle at the camera, and never stand downrange of it.

## Install

### Raspberry Pi 5 / Raspberry Pi OS 64-bit

Install on current 64-bit Raspberry Pi OS Trixie. The GUI Qt wheels require
glibc 2.39 or newer; Bookworm's system glibc is below that wheel floor. See
[Raspberry Pi installation and hardware testing](docs/RASPBERRY_PI.md) for
system packages, USB webcam setup, audio checks, CSI limitations and hardware
acceptance commands.

### Windows 10/11 x64

The supported source workflow requires 64-bit Windows 10 or 11, Python 3.12+
and [uv](https://docs.astral.sh/uv/). A camera and microphone are needed for
live training; CLI help, plans, saved reports, and artwork editing can be
explored without starting a capture session. Allow Windows camera and
microphone access when prompted. The application cannot verify that a firearm
is unloaded; follow the safety instructions above every time.

Clone and sync the locked base dependencies:

```bash
git clone https://github.com/aysark/opendryfire && cd opendryfire
uv sync
```

To run the synthetic suite, use `uv run --frozen pytest src/tests -q`. The
suite does not qualify camera, microphone, printer, or physical target
accuracy. Raspberry Pi 5 with 64-bit Raspberry Pi OS supports USB V4L2
webcams; CSI camera support is limited as described in the [Raspberry Pi
guide](docs/RASPBERRY_PI.md). Physical hardware behavior still requires
user verification.

The optional desktop shell uses PySide6-Essentials (widgets only; it does not
install Qt PDF or WebEngine modules). Install and launch it with:

```bash
uv sync --frozen --extra gui
uv run --frozen --extra gui dryfire-gui
```

The existing `dryfire` CLI remains available and unchanged. The GUI provides
camera preview, guided first-run device setup, preferences and a read-only
Diagnostics page; it does not run drills or score shots.

For the Target Library workflow, see the [Target Library guide](docs/TARGET_LIBRARY.md).
On Windows, the generic camera preview offers a backend selector. The default
uses the existing MSMF capture path. The optional DirectShow (MJPEG 1080p/30)
mode requests that format at open time and verifies the delivered frame size
and MJPEG negotiation. If the camera cannot provide it, choose the default.
The DirectShow mode has been measured on a Logitech C922; other camera hardware
still needs validation.
The preview also lets you choose a numeric camera index, resolution, and frame
rate. Verified device names appear as selectable choices. Windows native camera
names with unverified OpenCV index mappings are shown separately; select their
numeric index explicitly. The preview displays delivered frame dimensions and
measured capture FPS, which may differ from the requested format. Settings are
locked until capture has stopped and the camera has been released.
The Preferences page has **Save** and **Restore Defaults** controls. Save writes
the current preview camera index, backend, requested resolution/FPS and window
geometry to `~/.dryfire/gui.json`; it does not alter CLI `config.json`. Restore
Defaults resets the GUI controls and window size in memory; click Save to keep
those defaults for the next launch. Invalid GUI preferences are ignored with a
visible message and the original file is left available for repair.
On first run, Home and Settings guide camera and format selection. Start preview, check the image and delivered format, then
Stop and select **Confirm preview and save setup**. A failed or unrendered
preview cannot complete this guided step. Camera errors remain visible while
the worker releases the device; retry after the controls return.
Preferences also offers **Back up saved preferences** and **Restore from
backup**. Backup exports the saved `gui.json` settings to a chosen JSON file.
Restore validates the file and platform before atomically replacing GUI
preferences. Invalid or failed restores keep the existing file and controls.
These actions are unavailable while the camera is active or stopping.
Diagnostics shows application and library versions, the active camera backend,
capture status, requested and delivered frame sizes and FPS, startup time to
the first captured frame, cumulative read failures and recent GUI log messages.
It refreshes while the Diagnostics page is selected and keeps final session
statistics after Stop. Logs are bounded in memory, with camera identifiers and
exception details excluded. The page does not save frames or change camera
controls. Requested FPS may differ from measured FPS as lighting changes.

The package is `opendryfire`; the command is `dryfire`. macOS prompts for camera
and microphone access on first run â€” both are required.

## Quick start

```bash
uv run dryfire probe                   # what cameras and mics exist
uv run dryfire use-camera iphone       # pick one by name
uv run dryfire calibrate --setup f-15  # click the four A-zone corners
uv run dryfire autocal                 # measure the room, set thresholds
uv run dryfire spike                   # fire ~10 shots; measures your laser
uv run dryfire autocal                 # again, now sized to the real dot
uv run dryfire audiocal                # separate clicks from room noise
uv run dryfire run F15                 # go
uv run dryfire report                  # what previous sessions said
```

Order matters. `calibrate` first, so thresholds are measured against the target
plane rather than the whole room. `autocal` twice is deliberate: the first pass
gives `spike` thresholds to detect with, `spike` measures how big your laser
actually is, and the second pass sizes the detector's limits to that measurement
instead of assuming. It will tell you which it did.

**Camera placement:** two to four feet from the target, off to one side â€”
**never** downrange or in the muzzle line. Perspective is removed
mathematically, so an oblique view costs nothing. Keep bright red things out of
frame; a charger LED is nearly as red as a 635nm laser, and `autocal` will say
so and point at it.

## How it works

**The microphone answers *when*. The camera answers *where*.**

The start beep is played *and recorded on the same stream* as the striker click:

    draw_time = (click_sample âˆ’ beep_sample) / 48000

Output latency, input latency and USB jitter cancel, because they apply to both
events equally. Video timestamps are never used for timing â€” consumer webcams
cap near 30fps, which quantises a video-derived time to 33ms before the driver's
pipeline delay is even counted.

Position comes from a homography clicked off the target's **own** A-zone, so the
reference points sit in the same plane as the surface being scored. Markers on a
board behind a standing target do not, and skew every hit by about 0.3â€³ â€”
invisible in the output.

Every shot needs **both** a flash and a click within 150ms. Click with no flash
is a slide rack; flash with no click is a reflection, discarded. That fusion is
what makes this work in an ordinary room.

## Plans

What you run is a TOML file, not code. `dryfire plan` shows the active one.

```toml
[[setups]]
key = "f-15"
target = "uspsa"           # or "b8"
scale_denominator = 5      # 1/5 scale
stand_distance_ft = 9.0    # â†’ 15 yd equivalent, derived

[[blocks]]
key = "F15"
name = "Distance Refinement"
setup = "f-15"
timed = false
reps = 10
```

Save yours as `~/.dryfire/plan.toml` or pass `--plan`. Blocks are timed (with an
optional par ladder that tightens as you go clean) or untimed. Targets built in:
USPSA/IPSC Metric and NRA B-8, both defined in real inches at full scale.

Sessions land in `~/.dryfire/sessions/` as JSON; `dryfire vault ~/notes` adds
Markdown export with group size, hit count and group shape classified to a fix.

## Hardware

**Cartridge.** Any firing-pin-activated laser cartridge. The property that
matters is **pulse length**: ~100ms gives 3 frames at 30fps. Some cartridges
flash for ~1ms and a camera will miss most of those â€” a hardware limit no
software fixes, so check before buying. Tuned for red 635-650nm.

**Camera.** Anything OpenCV can open, addressed by *name* rather than index. If
you use an iPhone, Center Stage is disabled per session automatically â€” it pans
and crops to follow people, which silently invalidates a calibration.

**Microphone.** Any. `audiocal` places the threshold between your room noise and
your striker click, and says so plainly if the two overlap.

## Known limits

- **Multi-shot strings are not true splits.** A striker-fired pistol is dead
  until the slide is cycled, so a laser-scored string is one shot per rack. Rack
  time is measured separately. Physics, not a bug.
- **Only the break is visible.** The laser is off while you aim, so one shot
  cannot show how far you dipped. Read group *shape* over ten instead.
- **Manual exposure is often unavailable** on macOS built-in and Continuity
  cameras. Compensated with red-dominance testing and a target-plane mask.
- **Platform validation remains hardware-limited.** CI runs synthetic tests on
  macOS and Linux, plus base and offscreen GUI tests on Windows. Windows C922
  camera preview has been validated, but complete physical scoring accuracy
  and overlay alignment remain unaccepted. Raspberry Pi/Linux ARM64
  qualification is deferred.
- **IDPA background artwork may not match its measured geometry.** The preset
  keeps the imported 565 × 771 reference image unchanged. Its crop, perspective,
  and proportions can differ from the physical target and the saved scoring
  geometry. Do not resize or reposition the image to make the overlay look
  aligned; verify measurements and projected alignment against the physical
  target. Software preview alone does not establish physical accuracy.
- **Legacy Results replay has incomplete position data.** Older saved runs may
  lack the artwork snapshot or scale needed to reproduce their original shot
  marker positions. Older miss records without a measured location cannot be
  reconstructed, so replay may omit those markers or use the current target
  artwork. New runs retain an artwork snapshot and location-known status.

## Troubleshooting

- **No camera or an unsupported format:** close other camera applications,
  check Windows camera privacy permissions, reconnect the device, and use the
  Diagnostics page to compare requested and delivered dimensions/FPS. Stop
  preview before changing camera settings. If DirectShow fails format
  negotiation, return to the default backend.
- **Dark or unstable preview:** compare the same camera and lighting with one
  application open at a time. Windows camera controls vary by device and
  driver; OpenDryFire does not promise identical exposure behavior across
  backends.
- **Laser flashes are missed:** use `dryfire probe`, `dryfire autocal`, and
  `dryfire spike` diagnostics. Very short pulses, glare, reflections, focus,
  exposure, and camera frame rate can prevent reliable capture. A successful
  synthetic test does not establish physical detection accuracy.
- **Audio timing fails:** close applications holding the microphone, check
  Windows microphone permission and selected input device, then rerun
  `dryfire audiocal`. Timing requires flash and click association; acoustically
  noisy rooms can prevent usable pairing.
- **Target Library preset does not load:** verify the preset JSON is UTF-8
  without a byte-order mark and that its referenced image path exists. Keep a
  backup before changing saved artwork or calibration.
- **GUI preferences or calibration appear missing:** confirm the active
  Windows user profile and its `.dryfire` directory. Do not copy personal
  calibration or artwork into a release bundle. Preserve saved data before
  repairing or replacing files.
- **A saved overlay looks wrong after re-locking:** stop and inspect the saved
  artwork/calibration compatibility diagnostics. Physical overlay sizing after
  re-locking remains an unresolved operator observation; do not infer physical
  accuracy from software tests alone.

## Development

```bash
uv run pytest src/tests -q     # synthetic suite, no hardware required
```

Synthetic frames and synthesised audio, modelling the awkward cases on purpose:
a dot whose core is blown to white with red only in its halo, a dropped frame
mid-pulse, a cream target on warm red-dominant wood, a striker click as a
broadband burst over room tone.

`docs/DESIGN.md` records why each threshold is what it is, including the
approaches that were killed and the measurements that killed them â€” read the
relevant section before changing a constant. [CONTRIBUTING.md](CONTRIBUTING.md)
has the rest; two rules carry most of the weight: measure rather than guess, and
fail loudly rather than plausibly, because a wrong number that looks reasonable
corrupts a training log for months.

Bug reports are far more useful with `dryfire probe`, `autocal` and `audiocal`
output attached â€” most detection problems are a room, not a bug, and those
commands say which.

## License

Apache-2.0. The copyright notice, the licence and the contents of `NOTICE`
travel with the code and with any derivative work.

**Third-party licensing:** Windows application dependencies include libraries
under additional licenses, including LGPL terms. Review
[`docs/THIRD_PARTY_NOTICES.md`](docs/THIRD_PARTY_NOTICES.md) and the bundled
license and notice files for applicable terms, source information, and
recipient rights. OpenDryFire itself remains Apache-2.0.
