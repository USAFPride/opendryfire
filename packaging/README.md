# Windows portable packaging

The portable target is a Windows x64 PyInstaller one-directory bundle. Build
on Windows x64 with Python 3.12+ and `uv`; PyInstaller does not cross-compile.
The CLI and GUI remain separate executables in one `OpenDryFire` directory.

## Build from a clean source commit

```powershell
uv sync --frozen --extra gui --group packaging
uv run --frozen --extra gui --group packaging python packaging/build_portable.py
```

The build script refuses a dirty Git worktree, uses the exact project version
and source commit in its output directory and `release-info.json`, and refuses
to overwrite a previous output. Build output is placed below
`dist/p7-portable-<version>-<commit>/OpenDryFire/`; PyInstaller work files and
its local configuration are placed below `build/`. Both locations are ignored
by Git.

Before analysis, the build checks that `opendryfire`, `opendryfire.cli`, and
`opendryfire.gui` resolve inside this checkout's `src` directory. It rejects
Python import paths outside the checkout, active interpreter, standard library,
and installed dependency locations. The PyInstaller child runs with Python
isolated mode (`-I`) and a scrubbed environment so inherited `PYTHONPATH`,
`PYTHONHOME`, and other `PYTHON*` variables cannot select code from another
worktree. The spec repeats the source-origin check before constructing either
analysis. These checks are covered by `src/tests/test_packaging_source_isolation.py`.
Run that focused regression with:

```powershell
uv run --frozen --extra gui --group packaging pytest src/tests/test_packaging_source_isolation.py -q
```

The spec includes only repository-owned runtime inputs: all bundled plan TOML
files and the default USPSA and IDPA diagram images. It does not scan or copy
`~/.dryfire`, home directories, test profiles, logs, captures, or other
development files. On first launch the application continues to create its
normal user data in that user's `~/.dryfire` directory.

The Qt GUI bundle includes the Windows platform plugins, the Qt Multimedia
plugins, and imports under `PySide6.QtMultimedia`. PyInstaller collects their
native dependencies into the onedir layout. The build script writes a fresh
`native-binary-inventory.csv` containing relative paths, sizes, and SHA-256
hashes for every `.exe`, `.dll`, and `.pyd` in that output. It never reads a
previous build's inventory.

## Smoke checks

Use an isolated profile so the smoke run cannot seed or change the operator's
normal preferences, artwork, calibration, or session files. In PowerShell,
from the repository root:

```powershell
$bundle = Resolve-Path 'dist\p7-portable-<version>-<commit>\OpenDryFire'
$profile = Join-Path $env:TEMP ('opendryfire-portable-smoke-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $profile | Out-Null
$env:USERPROFILE = $profile
$env:HOME = $profile
$env:HOMEDRIVE = Split-Path $profile -Qualifier
$env:HOMEPATH = $profile.Substring($env:HOMEDRIVE.Length)
& (Join-Path $bundle 'dryfire.exe') --help
& (Join-Path $bundle 'dryfire.exe') plan
& (Join-Path $bundle 'dryfire.exe') targets
& (Join-Path $bundle 'dryfire-gui.exe')
```

The final command opens the GUI; close it after checking startup and the
Diagnostics page. These are local smoke checks, not camera, microphone,
Windows-version, antivirus, or clean-machine acceptance. Keep the new inventory
with the exact tested bundle and record those host-specific results separately.

## Release gates still open

Before distribution, inspect the newly generated inventory and reconcile every
bundled native component with its license and notice requirements. The existing
Qt/FFmpeg and numerical-library redistribution review is not a substitute for
inspection of this actual package. Verify installation-free startup, shutdown,
camera and audio behavior, and user-profile isolation on clean Windows hosts.

The project owner has temporarily accepted the two Qt 6.12.1 font risks under
the assumptions and mitigations in `docs/RELEASE_SECURITY_NOTICE.md`. Include
that notice in any Windows bundle. Recheck for a verified fixed PySide wheel,
update and test the lock if available, and rescan native components. The
security-risk acceptance does not waive the separate licensing gate: before
building, select the Qt commercial or open-source licensing path and document
the applicable notices, source offer, and LGPL relinking/replacement rights
for the exact bundle. The license files currently collected from development
wheels do not establish that compliance.

Physical acceptance is also incomplete. Operator-reported issues remain around
occasional missing laser detections, inconsistent physical classification, and
an oversized overlay after re-locking. Existing synthetic regressions verify
software event retention/progression and overlay revision consistency; they do
not establish physical detection or classification accuracy, and the oversized
overlay symptom has not been reproduced. See `docs/DESIGN.md` and the
acceptance evidence package for the verified findings and limitations.
