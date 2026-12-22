# General engineering audit

Reviewed 2026-12-22 against `92afb11` and the pre-existing working-tree changes
to `pyproject.toml` and `uv.lock`. Evidence comes from repository inspection,
a parsed TOML comparison and a lock check. No application, tests, builds or
hardware sessions were run. CI observations describe workflow configuration.

## Governance

**Verified.** [CONTRIBUTING.md](../CONTRIBUTING.md) calls for focused changes,
regression tests, measured thresholds and updates to [DESIGN.md](DESIGN.md)
when the rationale changes. [CLAUDE.md](../CLAUDE.md) details the engineering
invariants. [AGENTS.md](../AGENTS.md) collects these expectations for agents.
The [workflow](../.github/workflows/tests.yml) covers pull requests, pushes
to main and manual runs.

**Open.** The README lists 185 tests and CLAUDE.md lists 154. Use collected
results when reporting coverage and remove stale counts in a future docs pass.
No tracked SECURITY.md or CODEOWNERS was found. Confirm a private vulnerability
reporting route and review ownership with maintainers. Hosted branch protection,
required checks and repository security settings were outside this review.

## Dependencies and security

**Verified.** The only manifest change removes `reportlab>=5.0.0`. A
case-insensitive search found no ReportLab references in tracked source or
tests. In the [lockfile](../uv.lock), the root dependency and requirement
entries are gone along with ReportLab 5.0.0 and its two dependencies,
charset-normalizer 3.5.1 and Pillow 12.3.0. Lock revision changed from 3 to 5.
After accounting for those edits, both parsed TOML files matched HEAD,
including all retained package versions and artifact hashes.

`uv lock --check` passed with uv 0.14.0 and CPython 3.12.16 (19 packages).
The runtime requirements are NumPy, OpenCV, SciPy, sounddevice and Darwin-only
PyObjC AVFoundation. The dev group adds pytest. Hatchling is declared separately
as the build backend in [pyproject.toml](../pyproject.toml).

On Windows, `uv sync --frozen --python 3.12` succeeded with CPython 3.12.16
and installed 13 packages into `.venv`. Imports succeeded for NumPy 2.5.2,
OpenCV (`cv2`) 5.0.0, SciPy 1.18.0, sounddevice 0.5.6 and cffi 2.1.1.
The OpenCV distribution version is 5.0.0.93. `uv pip check` against that
environment exited with code 0 and reported all 13 installed packages
compatible. These checks did not exercise camera or audio hardware.

After removal of ReportLab and its unused dependencies, the completed Windows
runtime and development `pip-audit` scans each exited with code 0 and reported
zero known vulnerabilities. These are results for the scanned Windows Python
environments. No specific vulnerability is claimed for ReportLab.

**Open.** Audit native libraries and dependencies resolved for other platforms,
including Darwin-only PyObjC. Review build dependencies separately.
The workflow syncs with `--frozen` but lacks an explicit freshness check or
advisory scan. Consider checking freshness before sync and scanning the resolved
packages across platform markers. The workflow references checkout and setup-uv by major
version tags. Consider pinning reviewed commits and arranging updates.

## Licensing and attribution

**Verified.** [LICENSE](../LICENSE) contains Apache License 2.0.
[NOTICE](../NOTICE) records “Copyright 2026 Aysar Khalid” and credits software
developed by Aysar Khalid. The manifest declares Apache-2.0 and lists both
files under `license-files`. The README and contribution terms agree.

**Open.** Before redistribution, inspect the wheel and source archive for
LICENSE, NOTICE and preserved attribution. Check modified-file notices against
LICENSE section 4 and inventory licenses and notices for any bundled
third-party software, including native components. Artifact contents and
third-party compliance remain unverified.

## Preliminary platform compatibility

| Platform | Verified in repository | Still to verify |
| --- | --- | --- |
| macOS | Primary documented platform and sole OS classifier. CI includes macOS. AVFoundation supports named devices, with a system_profiler fallback for names. | Recheck device identity after reconnects, effects, permissions and delivered formats on representative hardware. |
| Linux | Ubuntu CI installs libGL, GLib and PortAudio for synthetic tests and CLI checks. | Validate actual capture, audio duplex, desktop windows and device permissions on a Linux workstation. |
| Windows | No Windows CI job. The Darwin dependency is conditional. Optional tracker export uses `strftime("%-m/%-d/%Y")` and default text encoding in [vault.py](../src/opendryfire/vault.py). | Check clean installation and synthetic tests, then date formatting and Unicode round trips in a temporary vault. Hardware support remains unverified. |

Outside macOS, [devices.py](../src/opendryfire/devices.py) normally returns
an empty name list and [camera.py](../src/opendryfire/camera.py) uses
`CAP_ANY`. Numeric selection bypasses the named-device identity check.
Device reordering could associate a calibration with the wrong camera.
The camera-open error also gives macOS-specific permissions advice.

Before expanding support claims, record OS, backend and device versions,
compare requested and delivered frame sizes and rates, reconnect devices
and verify the selected lens. Check 48 kHz full-duplex audio, calibration
windows and both session paths. Keep these results separate from CI evidence.
