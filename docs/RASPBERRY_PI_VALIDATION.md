# Raspberry Pi validation guide

Use this guide to record a reproducible Raspberry Pi compatibility check. The
project requires Python 3.12 or newer. This procedure uses Python 3.12 and the
repository lockfile. It checks dependency installation, imports, a generic USB
webcam preview and audio device enumeration. It does not establish reliable
shot scoring or hardware support by itself.

## Requirements

- A Raspberry Pi model capable of running a 64-bit operating system.
- A 64-bit Raspberry Pi OS installation. Confirm with `getconf LONG_BIT` and
  `uname -m`; expect `64` and an ARM64 machine name such as `aarch64`.
- Python 3.12, `uv`, internet access for the initial package install, a USB
  webcam and an audio input/output device.
- A desktop session for the OpenCV preview window. Headless systems can check
  camera capture, but cannot pass the visible preview criterion.

Do not assume the OS image's default Python is 3.12. Confirm the selected
interpreter directly:

```bash
python3.12 --version
python3.12 -c 'import platform; print(platform.machine(), platform.architecture())'
```

Install native libraries and basic tools with APT:

```bash
sudo apt update
sudo apt install -y git python3.12 python3.12-venv libgl1 libglib2.0-0 libportaudio2
```

If the configured Raspberry Pi OS repository does not provide Python 3.12,
stop and choose a supported repository or a Python 3.12 installation method.
Do not replace or modify the OS-managed Python. Raspberry Pi OS requires
third-party Python packages to be installed in virtual environments.

Install `uv` using the official instructions at
[docs.astral.sh/uv](https://docs.astral.sh/uv/), then confirm it is available:

```bash
uv --version
```

## Frozen installation and imports

Clone the repository and install exactly the locked project dependencies:

```bash
git clone https://github.com/aysark/opendryfire.git
cd opendryfire
uv lock --check
uv sync --frozen --python 3.12
uv pip check --python .venv/bin/python
```

Check architecture and import the native dependencies from the project
environment:

```bash
.venv/bin/python -I - <<'PY'
import importlib
import platform

print(platform.python_version(), platform.machine(), platform.architecture())
for name in ('numpy', 'cv2', 'scipy', 'sounddevice', 'cffi'):
    module = importlib.import_module(name)
    print(name, module.__version__)
PY
```

Record the Pi model, OS release (`cat /etc/os-release`), kernel (`uname -a`),
Python and uv versions, and command output. Imports and `pip check` are software
compatibility evidence, not device observations.

## Generic webcam preview

Connect a USB webcam and run:

```bash
uv run --frozen --python 3.12 dryfire probe
```

On Linux the application uses OpenCV's generic capture backend and numeric
camera indices; named camera enumeration is not implemented for this platform.
Use the probe output to identify a camera that opens and returns frames. Confirm
that the preview shows the intended webcam, remains live for at least 30
seconds, and closes cleanly with the displayed quit key. Record the selected
index, reported dimensions and observed behavior after disconnecting and
reconnecting the webcam. Do not assume an index remains associated with the
same physical camera after reconnect.

If the probe lists devices but a preview cannot be opened, check desktop camera
permissions, competing applications and `/dev/video*` device access. Record
the actual OpenCV backend and delivered frame size where available. A working
preview does not verify calibration or scoring accuracy.

## Audio enumeration

The same probe command reports audio devices when sounddevice can initialize
PortAudio. Confirm that at least one intended input and output are listed and
record their names, host APIs and default-device markers. Then run:

```bash
uv run --frozen --python 3.12 dryfire audiocal
```

Verify that the selected microphone records room audio and a striker-like
click, and that calibration reports measurable separation. This is an
interactive device check; imports alone do not demonstrate audio enumeration,
full-duplex operation or usable click detection. Do not report successful
timing until both the beep and click are captured on the same stream.

If PortAudio reports that it cannot initialize or connect to a host, check
that the OS audio service is running and that the user session can access it.
For PulseAudio-compatible systems, inspect `pactl info` and
`pactl list short sources` / `pactl list short sinks`. On PipeWire systems,
check the PipeWire and session-manager services and available audio nodes.
Capture the exact error and host API; do not treat a successful Python import
as an audio pass.

## Acceptance criteria

Mark each result separately as pass, fail or not run:

1. **64-bit platform:** `getconf LONG_BIT` is 64 and `uname -m` identifies the
   ARM64 OS userspace.
2. **Python and install:** Python is 3.12; `uv lock --check`, frozen sync and
   `uv pip check` all exit successfully.
3. **Imports:** NumPy, OpenCV, SciPy, sounddevice and cffi import from `.venv`
   under the ARM64 interpreter.
4. **Camera:** the intended generic webcam opens, delivers frames and provides
   a stable visible preview for 30 seconds; selected index and dimensions are
   recorded.
5. **Audio:** intended input and output devices enumerate; interactive capture
   and audiocal complete without a PortAudio initialization error.
6. **Evidence:** record model, OS, kernel, device models, versions, command
   output and any failures. Keep software checks, device checks and scoring
   observations distinct.

Passing these criteria establishes the tested software and device behavior on
the recorded setup. It does not establish support for every Raspberry Pi,
camera, audio adapter or OS release. Validate calibration, capture during
timed and untimed reps, and scoring separately before making those claims.
