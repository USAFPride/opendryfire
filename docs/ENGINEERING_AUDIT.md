# General engineering audit

Reviewed 2026-12-22 against `92afb11` and the pre-existing working-tree changes
to `pyproject.toml` and `uv.lock`. Evidence comes from repository inspection,
a parsed TOML comparison and a lock check. No application, tests, builds or
hardware sessions were run locally. CI observations below come from the
2026-12-22 GitHub Actions logs and distinguish job results from hardware tests.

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
The workflow now checks lock freshness before frozen sync and pins checkout
and setup-uv to full commit SHAs. Advisory scanning across platform markers
and a process for updating the pins remain open.

## Hosted CI observations (2026-12-22)

[Manual run 51033221195](https://github.com/USAFPride/opendryfire/actions/runs/51033221195)
used commit `476e52d`. Its Windows dependency compatibility job succeeded:
`uv lock --check`, frozen Python 3.12 sync, `uv pip check` and imports of NumPy,
OpenCV, SciPy, sounddevice and cffi all passed. This job did not run pytest,
the CLI checks or hardware capture.

Ubuntu installed the listed native libraries and synced dependencies, but
`uv run pytest src/tests -q` stopped during collection with three errors.
Importing `opendryfire.audio` initialized sounddevice/PortAudio, which raised
`PortAudioError` (-9999): `PulseAudio_Initialize: Can't connect to server`.
No test cases ran, and the later CLI checks were skipped. The unpinned Ubuntu
job selected CPython 3.14.4 from `/usr/bin/python3`; Windows explicitly used
Python 3.12. The log attributes the collection failure to PortAudio's missing
PulseAudio server, not to a demonstrated Python 3.14 incompatibility.

Both jobs logged a runner warning that `actions/checkout@v4` and
`astral-sh/setup-uv@v5` target deprecated Node.js 20 and were forced onto
Node.js 24. setup-uv also emitted Node deprecation warnings for `punycode`
and, on Windows, `url.parse()`. These warnings did not fail the Windows job.
The macOS job was canceled before any steps ran, so macOS validation remains
open. The overall workflow conclusion is canceled, despite the completed
Windows success and Ubuntu failure. [Earlier manual run
51032908047](https://github.com/USAFPride/opendryfire/actions/runs/51032908047)
also had an Ubuntu test failure and a macOS job canceled before steps.

[PR run 51035425818](https://github.com/USAFPride/opendryfire/actions/runs/51035425818)
at `e12fc08` used the pinned toolchain and runners. The Windows dependency
job passed again. Ubuntu 24.04 completed test collection and ran the suite
under Python 3.12: 198 passed and one failed in
`test_block_f_is_untimed_by_default`. The test expects `BLOCKS["F15"].timed`
to be false, but the bundled plan sets `F15` to `timed = true` and
`start_par = 2.5`. The CLI checks were skipped after that failure. The macOS
15 job was still queued when reviewed, so it supplies no validation yet.

Upstream tracking: [aysark/opendryfire#1](https://github.com/aysark/opendryfire/issues/1),
opened to clarify the F15 test-versus-plan inconsistency, is open as of
2026-12-22. The report links the Ubuntu CI failure and identifies upstream
commit `92afb11` as the change that made F15 timed.

This assertion mismatch predates the fork. At upstream commit `92afb11`,
the test already expected an untimed F15; `git blame` attributes that assertion
to initial commit `7cac278`. The plan's `timed = true` and `start_par = 2.5`
were introduced by upstream commit `92afb11`. `git diff 92afb11..e12fc08`
shows no changes to the test, plan or plan loader. Resolve the upstream
test-versus-plan intent before changing either; no application or test fix is
claimed by this CI run.

The fork now marks only `test_block_f_is_untimed_by_default` as a strict
expected failure, referencing upstream commit `92afb11`. The original
assertions remain intact while the intended F15 default is unresolved.
`raises=AssertionError` limits the marker to assertion failures; unrelated
exception types still fail. `strict=True` makes an unexpected pass fail CI,
requiring review and removal of the marker when the mismatch is resolved.
This acknowledges the inherited inconsistency without changing the bundled
plan or application behavior. All other tests retain their existing behavior.
Local Windows validation with Python 3.12 reproduced the unmarked failure,
then reported 198 passed and one expected failure after the marker was added.
The suite emitted 13 sounddevice warnings about deprecated NumPy array shape
assignment. These are synthetic results, with no hardware session performed.

[PR run 51037142474](https://github.com/USAFPride/opendryfire/actions/runs/51037142474)
at `7de3e55` passed both Linux ARM64 and Windows dependency compatibility jobs.
The native `ubuntu-24.04-arm` job verified `aarch64`, installed the Linux
audio/video libraries, checked lock freshness, synced frozen dependencies,
ran `uv pip check` and imported NumPy, OpenCV, SciPy, sounddevice and cffi.
Windows passed its lock, installation, package compatibility and import checks.
Both used Python 3.12 and uv 0.14.0 with the pinned actions. These jobs establish
dependency compatibility; they do not run the full test suite or exercise
camera or audio hardware.

Ubuntu 24.04 again reported 198 passed and one failed in 27.80 seconds, with
the same upstream F15 assertion described above. CLI checks were skipped.
macOS 15 was canceled before any steps ran; the overall run is canceled.

Workflow concurrency now groups runs by workflow name, event type and PR
number (falling back to the Git ref), with `cancel-in-progress: true`.
Superseded runs within that group are canceled; unrelated PRs and event types
have separate groups. This records the configured policy, not proof that it
caused the observed cancellations. Documentation path filtering remains deferred.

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
| Linux | Ubuntu 24.04 ran 199 synthetic tests: 198 passed and the upstream F15 assertion failed. Native ARM64 dependency checks passed. | Resolve the test-versus-plan mismatch, complete CLI checks, then validate actual capture, audio duplex, desktop windows and device permissions on a Linux workstation. |
| Windows | The CI dependency job passed lock, install, package compatibility and native import checks. The Darwin dependency is conditional. Optional tracker export uses `strftime("%-m/%-d/%Y")` and default text encoding in [vault.py](../src/opendryfire/vault.py). | Run synthetic tests, then check date formatting and Unicode round trips in a temporary vault. Hardware support remains unverified. |

Outside macOS, [devices.py](../src/opendryfire/devices.py) normally returns
an empty name list and [camera.py](../src/opendryfire/camera.py) uses
`CAP_ANY`. Numeric selection bypasses the named-device identity check.
Device reordering could associate a calibration with the wrong camera.
The camera-open error also gives macOS-specific permissions advice.

Before expanding support claims, record OS, backend and device versions,
compare requested and delivered frame sizes and rates, reconnect devices
and verify the selected lens. Check 48 kHz full-duplex audio, calibration
windows and both session paths. Keep these results separate from CI evidence.
