# Raspberry Pi 5 installation and hardware checks

## Supported baseline

Use a Raspberry Pi 5 with current 64-bit Raspberry Pi OS Trixie. Qt for Python
6.12.1 ARM64 wheels require glibc 2.39 or newer; Raspberry Pi OS Bookworm's
glibc does not meet that wheel tag. Python 3.12 is installed by `uv`, so the
system Python version does not need to be changed. This is software guidance,
not a claim that every Pi camera or audio device has been physically qualified.

## Install

```bash
sudo apt update
sudo apt install -y libgl1 libglib2.0-0 libportaudio2 libegl1 libva2 libpulse0 \
  libxkbcommon-x11-0 libxcb-cursor0 v4l-utils alsa-utils
curl -LsSf https://astral.sh/uv/install.sh | sh
. "$HOME/.local/bin/env"
git clone --branch feature/rpi5-arm64 https://github.com/USAFPride/opendryfire.git
cd opendryfire
uv sync --frozen --extra gui
uv pip check
```

The application runs inside the project virtual environment; Raspberry Pi OS
Bookworm and later protect system Python from pip installs. The GUI depends on
the project's locked PySide6 wheels. Keep the OS and its graphics/audio
libraries current through `apt`.

## USB webcam and audio checks

Connect a UVC USB webcam, then inspect kernel nodes and the application view:

```bash
v4l2-ctl --list-devices
ls -l /dev/v4l/by-id /dev/video* 2>/dev/null
uv run dryfire probe
uv run dryfire-gui
```

Linux camera records and stable `/dev/v4l/by-id` links are advisory; OpenCV
opens the numeric V4L2 node and reports unverified identity. Check the delivered
format shown by the application and reject unexpected size or format. Set the
camera and printed-target calibration in the GUI before scoring.

Check that the USB audio interface or microphone and speaker are visible:

```bash
arecord -l
aplay -l
uv run dryfire audiocal
```

Select working input/output devices in the desktop session's audio controls.
If the device nodes are inaccessible, inspect the desktop user's `/dev/snd`
permissions and session audio service; don't run the application as root.

## CSI camera limitation

Raspberry Pi CSI modules on current Raspberry Pi OS use libcamera/Picamera2.
OpenDryFire currently captures through OpenCV V4L2 and does not instantiate
Picamera2. A CSI sensor is usable only if the OS exposes a working capture node
that OpenCV V4L2 can open. Otherwise use a USB UVC webcam. Do not install
`v4l2loopback` or add a second camera stack as a workaround for scoring without
separate validation.

## Performance and manual acceptance

The Pi 5's actual frame rate, temperatures, and audio latency depend on camera,
USB bus, desktop and thermal conditions. Start at 640x480 or 1280x720, avoid
assuming 1080p is sustainable, and use `dryfire probe` plus the displayed
capture timing to check the actual delivered stream. Do not relax detection or
scoring thresholds to compensate for dropped frames. Keep the Pi ventilated;
record resolution, frame rate, backend, CPU/temperature observations and audio
device for each run.

For each supported USB camera and audio setup:

1. Run `uv run dryfire probe`; confirm the expected V4L2 node and delivered
   frame size, then reconnect the camera and confirm the report changes
   honestly if the node index changes.
2. Run `uv run dryfire-gui`; confirm preview, requested/delivered format,
   start/stop, and clean application shutdown.
3. Calibrate a printed target in the same plane as its scoring surface; use a
   known-position synthetic/physical dot only to check geometry, not to change
   scoring thresholds.
4. Run a short dry-fire session with an unloaded firearm and follow all safety
   instructions in README. Confirm both audio click timing and camera hit
   location work together; software checks alone do not qualify physical
   accuracy.
5. Record Pi model, OS release, kernel, camera make/model, V4L2 node, delivered
   format/FPS, audio device, and any failures. CSI results must be recorded
   separately from USB webcam results.

Automated software checks on ARM64 do not establish physical camera,
microphone, printer, target alignment, or scoring qualification.
