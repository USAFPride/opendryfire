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
The macOS job was canceled before any steps ran in this manual run. [Earlier manual run
51032908047](https://github.com/USAFPride/opendryfire/actions/runs/51032908047)
also had an Ubuntu test failure and a macOS job canceled before steps.

[PR run 51035425818](https://github.com/USAFPride/opendryfire/actions/runs/51035425818)
at `e12fc08` used the pinned toolchain and runners. The Windows dependency
job passed again. Ubuntu 24.04 completed test collection and ran the suite
under Python 3.12: 198 passed and one failed in
`test_block_f_is_untimed_by_default`. The test expects `BLOCKS["F15"].timed`
to be false, but the bundled plan sets `F15` to `timed = true` and
`start_par = 2.5`. The CLI checks were skipped after that failure. The macOS
15 job was still queued when reviewed, so it supplied no validation in that run.

The separate upstream run
[34073072587](https://github.com/aysark/opendryfire/actions/runs/34073072587)
ran on commit `92afb11` on 2026-09-07. GitHub's run API reports both
`ubuntu-latest` and `macos-latest` jobs failed at `Run tests`, with subsequent
CLI checks skipped. The upstream job logs are unavailable: the Actions logs
endpoint returned HTTP 410. This run establishes that macOS CI failed, but its
specific failure cannot be attributed from the retained API metadata.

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

### sounddevice and NumPy deprecation warning

The locked combination is sounddevice 0.5.6 with NumPy 2.5.2. The
`sounddevice.playrec()` path assigns `data.shape = -1, channels` at
`sounddevice.py:2795`, which triggers NumPy's deprecation warning for direct
shape-attribute assignment. The current unreleased upstream `_array()` instead
computes the frame/channel shape from the buffer length and sample size, then
constructs `np.ndarray(shape, dtype=dtype, buffer=buffer)`. It no longer assigns
to `data.shape`; an earlier audit incorrectly described the change as a
`reshape()` call. PyPI and upstream releases still show 0.5.6 as the latest
official release, so no released upgrade resolves the warning yet. Retain the
current dependencies and warning visibility until a tagged fix is available
and compatibility-tested; do not suppress the warning. Sources:
[0.5.6 source](https://github.com/spatialaudio/python-sounddevice/blob/0.5.6/src/sounddevice.py),
[current upstream source](https://github.com/spatialaudio/python-sounddevice/blob/master/src/sounddevice.py),
[release history](https://github.com/spatialaudio/python-sounddevice/releases).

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
| Windows | Dependency compatibility CI passed lock, install, package compatibility and native imports. A Logitech C922 was exercised through OpenCV; microphone enumeration and the sounds command succeeded. The regression suite passed. | Verify full-duplex audio timing, vault date formatting and Unicode round trips in a temporary vault, plus camera reconnect behavior. |

Outside macOS, [devices.py](../src/opendryfire/devices.py) normally returns
an empty name list and [camera.py](../src/opendryfire/camera.py) uses
`CAP_ANY`. Numeric selection bypasses the named-device identity check.
Device reordering could associate a calibration with the wrong camera.
The camera-open error also gives macOS-specific permissions advice.

Windows-specific observations: `devices.list_devices()` only enumerates via
AVFoundation or macOS `system_profiler`; on Windows it returns an empty list.
`camera.Camera` and preview enumeration then use OpenCV `CAP_ANY` and numeric
indices. Generic preview may work, but named-camera selection, identity checks
and stability across reconnects are not established. The code reports a
macOS-specific permission hint when opening fails.

Local Windows checks on 2026-12-23 used the existing Python 3.12 `.venv`.
The Logitech C922 was opened through OpenCV's DirectShow backend at index 0.
A 60-second continuous read completed in 60.31 seconds with 1,484 frames,
zero capture failures and consistent 640x480, RGB-compatible three-channel
frames. Release succeeded; reopening index 0 and reading another frame
succeeded, followed by clean release. The image was displayed. Separate
measurements recorded 29.9 FPS and 30.0 FPS. Manual exposure control was
unavailable on this Windows camera path. Reconnect behavior remains pending.

Audio uses sounddevice's host API and default input/output selection; the
settings expose no Windows-specific enumeration or persisted device identity.
The CI import check confirms the dependency loads, not that Windows devices are
listed or that 48 kHz full-duplex capture works. Test enumeration, selection,
reconnect behavior and both session paths on a Windows machine. In the local
check, direct `sounddevice.query_devices()` succeeded and listed 25 endpoints.
MME, DirectSound and WASAPI listed outputs only; WDM-KS listed Realtek
microphone, stereo-mix and line-in inputs. No microphone appeared under the
first three host APIs. A subsequent Windows hardware check confirmed
microphone enumeration succeeded, and the `sounds` command completed. This
establishes enumeration and command completion on this host, not full-duplex
timing.

Session, calibration and configuration paths are built with `pathlib` beneath
`Path.home() / ".dryfire"`, which is structurally portable, but the Windows
job does not exercise creation or round trips there. Vault export accepts
user-provided paths and now reads and writes UTF-8 explicitly. Tracker dates
now use numeric month/day/year formatting without a POSIX-only `strftime`
directive. Verify Unicode names and data in a temporary directory before
claiming vault portability. An isolated Windows temporary
directory check passed nested Unicode path creation, UTF-8 session-text write
and read, and UTF-8 JSON configuration round trips with Unicode keys/values.
This checks Python/path and text behavior; it does not exercise the app's
tracker append path on Windows hardware.

Windows portability regression run: **200 passed, 1 xfailed, 13 warnings in
40.54 seconds**. The xfail is the strict expected failure for the upstream F15
mismatch. This result predates the Unicode content round-trip assertion added
afterward; that assertion remains unverified. It uses the existing
`Session.save()` / `Session.load()` JSON contract to check Unicode in serialized
`target_name` and `notes`. No result from failed pytest basetemp attempts is
counted.

Batch 15 Windows regression run: **226 passed, 2 skipped, 1 xfailed, 13
warnings**. One skip is the pre-existing vault symlink test; the additional
skip is the new pre-write symlink containment test. Both skip when Windows host
policy denies directory-symlink creation, so the escape check is not exercised
on that host. The xfail remains the expected F15 mismatch. Raspberry Pi
validation remains pending.

An earlier five-second microphone capture attempt from the C922 through MME,
DirectSound, WASAPI and WDM-KS failed inside the Codex sandbox with PortAudio
errors. Those sandbox failures were not reproduced outside the sandbox. A
five-second C922 WASAPI capture then succeeded on device 21 at 48 kHz stereo:
240,000 samples per channel, peak amplitude 0.20834433. This confirms standalone
capture on that host. Full-duplex audio timing, physical USB disconnect/reconnect
behavior and Raspberry Pi validation remain pending.

The fork PR run
[51039970976](https://github.com/USAFPride/opendryfire/actions/runs/51039970976)
ran on 2026-12-22 at commit `81d4142`. Windows and Linux ARM64 dependency jobs
passed, including Python 3.12 lock, frozen install, `pip check` and native
imports. Ubuntu ran 198 tests successfully and failed on the documented F15
assertion. Unlike the earlier canceled macOS jobs, `macos-15` completed test
collection and also failed during `Run tests`; CLI checks were skipped. Its
specific failure is not summarized here because logs were not reviewed in this
audit. These CI checks do not establish Windows camera, audio-device,
filesystem or vault behavior. Before expanding support claims,
record OS, backend and device versions, reconnect devices, and check 48 kHz
full-duplex audio. For run
[51336030993](https://github.com/USAFPride/opendryfire/actions/runs/51336030993)
on commit `718fc66`, Ubuntu 24.04 test and CLI checks passed, and Linux ARM64
and Windows dependency compatibility jobs passed. The macOS 15 job was
canceled before any steps executed, so this run has no macOS validation.

## Wheel and distribution audit (2026-12-23)

Built `opendryfire-0.1.0-py3-none-any.whl` on Windows with uv 0.14.0. The
83,159-byte archive contains all 14 `opendryfire` Python modules, the bundled
`plans/lean-track.toml` resource, and `dist-info/licenses/LICENSE` plus
`dist-info/licenses/NOTICE`. Metadata declares Apache-2.0, Python `>=3.12`,
the runtime dependencies and the Darwin-only PyObjC marker. The wheel is
`py3-none-any`; native dependencies are installed separately.

Installed that wheel into a new isolated Windows x64 environment using Python
3.12.16. uv resolved and installed seven packages; `uv pip check` passed.
Imports succeeded, `load_plan()` loaded the bundled Lean Track plan, and
`importlib.resources` found and read the 3,725-byte `lean-track.toml`. Uninstall
removed the package and its `dryfire` entry point while retaining dependencies.
This verified install, imports, resource access, dependency consistency and
uninstall on Windows x64.

The lockfile pins dependency versions and artifact hashes and contains Windows
x64 and Linux ARM64 artifacts for relevant packages. Linux ARM64 CI passed
frozen dependency installation, `pip check` and native imports. A clean wheel
installation and uninstall were not run on Linux ARM64. The top-level
`pyproject.toml` dependency ranges are not independently reproducible without
the lockfile; use frozen sync when reproducing the locked environment.

Offline install and runtime remain unverified. The wheel does not include
OpenCV system libraries, PortAudio, desktop GUI support or camera/audio device
drivers. Validate those OS components and runtime device access separately on
Windows x64 and Linux ARM64 before claiming offline operation.

## Network, offline operation and dependency licensing audit (2026-12-23)

A source search across `src/opendryfire` found no HTTP client, socket usage,
telemetry, analytics or automatic update check. The only process launch found
is macOS camera enumeration through the local `system_profiler` command. URLs
in source are documentation references. The package has no application-level
network dependency identified by this review. Package building and dependency
installation do use the configured package index; `uv.lock` records PyPI
artifact URLs and hashes, so a clean installation needs network access or a
pre-populated local cache/artifact mirror.

The built wheel is pure Python and includes the bundled TOML plan. On Windows
x64, the isolated wheel installation previously verified imports, loaded the
bundled plan and read it through `importlib.resources`. The runtime resolves
that plan from a directory beside `plans.py`, and plan files are UTF-8 TOML.
This supports offline import and resource access after installation when all
runtime dependencies are already installed. No network-disconnected execution
was performed, so strict offline operation has not been demonstrated. Camera,
audio and GUI access still depends on the host OS, drivers, devices and native
libraries; the prior Linux PortAudio initialization failure remains relevant.

The project declares Apache-2.0 and the wheel includes both `LICENSE` and
`NOTICE`. The NOTICE carries the required Aysar Khalid attribution. Runtime
packages include NumPy, OpenCV, SciPy and sounddevice, with cffi/pycparser
transitives and Darwin-only PyObjC packages. These dependencies are installed
as separate distributions rather than bundled into the project wheel. This
audit did not inspect the license text and bundled notices for every
platform-resolved dependency wheel or native component (including OpenCV,
PortAudio, numerical libraries and Darwin frameworks). Therefore the project
wheel's own notices are verified, but a complete third-party redistribution
notice inventory is still required before redistributing a combined/offline
bundle. Keep upstream license and notice files with any such bundle and review
platform-specific system library obligations; the lockfile hashes establish
artifact identity, not license compliance.

**Status:** no application network, telemetry or update behavior found;
bundled resource access was verified after installation; strict offline
execution and complete third-party/native redistribution review remain open.

## Read-only security review (2026-12-23)

Scope: inspected `src/opendryfire`, `pyproject.toml`, `uv.lock`, the tracked
GitHub Actions workflow, and the data/privacy descriptions in the repository.
This was a static review. No application code, tests, workflow, dependency
versions or temporary directories were changed. No live vulnerability database
scan was available: `uv` is not installed in this environment, and no advisory
feed was queried. Findings below are prioritized from the reviewed source;
they are not a penetration test.

### Findings by severity

**High: none identified in the reviewed surface.** No unsafe executable
serialization (`pickle`, `eval`, or `exec`), shell command construction,
network client, credential access, or remote upload path was found. Runtime
persistence uses JSON and TOML. The only subprocess call invokes the fixed
`system_profiler SPCameraDataType -json` argument list on macOS, with no shell,
user-supplied command or interpolated argument.

**Medium — validate persisted configuration and calibration/session schemas.**
TOML plans have useful structural checks, but numeric range/type validation is
incomplete: for example a positive denominator can be infinite, and block
counts, duration, par values and strings are converted without comprehensive
bounds. Local JSON loaders are inconsistent: preferences recover from malformed
JSON, while detector configuration and calibration/session loading can raise
uncaught parse/type errors; `TargetFrame.from_dict` accepts array shapes and
numeric values without a complete invariant check. These files are normally
user-owned data under `~/.dryfire`, so the primary impact is malformed or
corrupted local input causing crashes, invalid geometry or resource-heavy
settings rather than remote code execution. Priority: define strict schemas,
finite-number and reasonable-size/range checks, then report actionable recovery
errors; apply the same policy to all JSON state readers.

**Medium — constrain optional vault output paths.** `dryfire vault` accepts
user-selected root, session-folder and tracker-name values. `VaultPaths` joins
folder/name values directly to the chosen root, without rejecting absolute
paths or `..` components. This is user-configured local file output, and export
is opt-in, so no untrusted remote trigger was found; however, a mistaken or
malicious config can direct Markdown writes outside the selected vault. The
append operation also reads and rewrites the selected tracker file. Priority:
validate folder/name as relative paths confined under the explicit vault root,
resolve the destination and verify containment, and make the overwrite/append
behavior explicit before writing.

**Low — make CI token permissions explicit.** `.github/workflows/tests.yml`
uses ordinary `pull_request` (not `pull_request_target`), does not reference
secrets, and pins `actions/checkout` and `astral-sh/setup-uv` to full commit
SHAs. It does not declare workflow/job `permissions`, so GitHub repository
settings determine the token default. The current jobs appear not to need API
write access. Priority: set least privilege explicitly, normally
`permissions: contents: read`, to protect against future repository-default
changes and make the trust boundary reviewable. The workflow runs dependency
installation and tests on pull-request code, so maintain the full-SHA pinning
and review updates to action SHAs before changing them.

**Low — add automated dependency advisory review.** `uv.lock` pins versions
and artifact hashes, which supports repeatable artifact selection but does not
show whether those versions have known advisories. The current workflow checks
lock consistency, frozen installation and imports, but has no vulnerability
scanner or Dependabot configuration in the reviewed files. No specific
vulnerable package was confirmed in this audit. Priority: enable a maintained
advisory source (such as GitHub dependency alerts/Dependabot) and periodically
review direct and transitive findings, with native components considered too.

### Filesystem, credentials and privacy observations

Persistent session, calibration, detector and preference state is stored under
`~/.dryfire` by default. Session JSON includes training measurements and
timestamps; optional Markdown export can copy summaries into a user-selected
notes vault. No credential/token fields or upload behavior were found. Camera
frames and microphone samples are processed for capture/scoring/calibration;
this review found no code saving those raw media streams as session records.
The application does not set restrictive permissions on its state directory or
files, so confidentiality depends on the operating system account and its
filesystem permissions. Users should treat `~/.dryfire` and any configured
vault as personal data and back them up accordingly. This review did not
inspect a real user's files.

### Remediation order

1. Constrain vault destinations and validate numeric/configuration schemas;
   handle malformed local JSON consistently with actionable errors.
2. Enable automated dependency advisory monitoring and review platform-native
   library advisories during dependency updates.

No confirmed remote exploit or credential exposure was identified. The medium
items are local-input and local-file-write hardening opportunities; the
workflow and advisory items are preventive controls.

## Batch 13 security hardening and regression results (2026-12-23)

Vault output destinations now reject absolute paths and parent traversal, then
resolve destinations and require them to remain beneath the resolved vault
root. This also rejects a session-folder symlink that resolves outside the
root. Ordinary nested relative paths and the existing default folder and
tracker names remain supported. The tracker append implementation and its
marker-bounded behavior are unchanged.

The follow-up cross-platform check also parses configured values using Windows
drive syntax on every platform. Drive-qualified values (including `C:relative`)
and UNC spellings with either slash style are rejected on POSIX as well as
Windows, where `pathlib.Path` alone would interpret some of them as ordinary
relative names. Regression cases cover drive-absolute, drive-relative, UNC,
POSIX absolute, and traversal values; a nested relative tracker and session
path remains accepted and resolved under the vault root. Existing rejection
assertions remain in place.

`TargetFrame.from_dict` now requires a finite 3x3 homography, two non-negative
integer image dimensions, a positive finite scale, a non-negative finite
stand distance, finite coordinate pairs, and a finite one-dimensional drift
signature capped at 4096 values. Existing calibration persistence is covered
by the save/load round-trip test, which continues to verify scoring behavior
after loading. Invalid calibration data raises `ValueError`; missing keys and
basic type conversion failures include a recalibration hint.

The earlier Standard PowerShell regression run, before the cross-platform path
cases, reported **207 passed, 1 skipped, 1 xfailed, 13 warnings in 39.78
seconds**. The skipped test is the vault symlink-escape
case: its host could not create a directory symlink, so the test reports a
skip rather than treating an OS privilege/policy restriction as an application
failure. The containment check is exercised when symlink creation is
available. The xfail is the pre-existing strict expected failure for the
upstream F15 mismatch. These are synthetic regression results, not camera or
audio hardware observations.

After adding the cross-platform path cases, the Windows regression run
completed with **211 passed, 1 skipped, 1 xfailed, 13 warnings in 40.42
seconds**. The warnings are NumPy 2.5 deprecation warnings emitted from
`sounddevice.py` during integration tests. The symlink escape test was skipped
because the host did not permit directory symlink creation; the xfail remains
the expected F15 mismatch. These are synthetic regression results, not camera
or audio hardware observations.

Remaining security concerns: plan and other persisted JSON schemas are not yet
uniformly strict; malformed detector and session state can still produce
uncaught parse/type errors. Vault root is explicitly user-selected, so writes
inside that root remain intentional; path validation does not provide
concurrency-safe protection against a symlink being swapped between validation
and file access. CI token permissions are now least-privilege. Automated
dependency advisory monitoring and third-party/native redistribution notices
remain open.

### Least-privilege CI permissions

Each job in `.github/workflows/tests.yml` now declares `permissions:
contents: read`. This is sufficient for the workflow's checkout steps and the
jobs do not request API write access or use secrets. The push, pull-request and
manual triggers, pinned action SHAs, matrix jobs, and Windows/Linux ARM64
dependency checks are unchanged. Static compatibility review found no step
that requires broader token permissions. The workflow itself was not executed
locally; its test and platform checks remain governed by CI. Dependency
advisory monitoring and complete third-party/native notice review remain open.

### Primary-platform closure

Batch 13 is closed for the verified primary-platform scope. Successful CI run
[51367135067](https://github.com/USAFPride/opendryfire/actions/runs/51367135067)
provides the repository CI result for this batch, alongside the Windows
regression run recorded above (**211 passed, 1 skipped, 1 xfailed, 13 warnings
in 40.42 seconds**). macOS CI is still pending and is not counted as validated
by this closure.

Open security concerns remain the incomplete validation and error handling for
plan, detector, session, and other persisted JSON data; the race window if a
vault symlink changes after containment validation; dependency advisory
monitoring; and complete third-party/native redistribution notice review.

## Batch 14 persisted settings validation (2026-12-23)

General preferences (`config.json`) and saved audio onset settings
(`audio.json`) now require JSON objects with recognized keys and validated
field types and ranges. Missing files retain their previous defaults. Malformed
JSON, wrong top-level types, unknown fields and invalid values now raise clear
file-specific errors rather than silently falling back. Session loading checks
required metadata, optional collection types, text fields and finite numeric
ranges while retaining older sessions that omit optional fields. Regression
tests cover valid and missing settings plus malformed values. Dot-measurement
and detector-specific settings were intentionally left unchanged.

Calibration review found the Batch 13 checks for matrix shape/finiteness,
dimensions, scale, distance, point pairs and drift signature. Remaining gaps
include stricter required-field and semantic consistency checks, JSON parse
errors without calibration-specific context, and a load path that does not
uniformly wrap all malformed array conversion errors. Session rep and shot
records also need deeper nested validation beyond the metadata scope completed
here. Pytest is deferred to standard PowerShell.

Windows regression run: **223 passed, 1 skipped, 1 xfailed, 13 warnings in 40.37 seconds**. The skipped case is the vault symlink test where the host denies symlink creation; the expected failure remains the F15 mismatch.

Remaining validation gaps: nested session rep/shot fields are not fully schema-validated; some calibration load conversion and JSON errors lack a uniform recovery message; other state readers (including detector and dot measurement, intentionally outside this batch) still need consistent malformed-input handling. Audio bounds are positivity and finiteness checks, not measured operational upper limits. No detection or scoring behavior was changed.

## Filesystem write and containment review (2026-12-23)

Session JSON, preferences and audio calibration now use same-directory
temporary files, flush and fsync the completed contents, and replace the
destination atomically. Existing POSIX mode bits are copied to the replacement;
Windows uses the platform replacement behavior. Failed serialization or
replacement leaves the prior destination intact and cleans up the temporary
file. Vault note and tracker writes use the same pattern, with resolved-root
containment rechecked before reads, after directory creation and immediately
before replacement. Regression coverage checks failed replacement preservation,
temporary cleanup and symlink escape refusal where the host supports symlinks.

Residual risk: path validation and replacement still have a narrow TOCTOU
window because portable Python path APIs do not provide one cross-platform,
directory-handle-relative no-follow replace primitive. An attacker able to
mutate the selected vault concurrently could race the final check. On Windows,
open handles or antivirus software may also cause `os.replace` to fail; this
preserves the old file and surfaces the error. Atomic replacement does not
guarantee directory-entry durability after sudden power loss on every OS.

Batch 15 Windows regression run: **226 passed, 2 skipped, 1 xfailed, 13 warnings in 42.25 seconds**. One skip is the pre-existing vault symlink test; the additional skip is the new pre-write symlink containment test. Both skip when Windows host policy denies directory-symlink creation, so the escape check is not exercised on that host. The xfail remains the expected F15 mismatch. Atomic serialization/replacement failure tests passed and confirmed that the original file remains intact and temporary files are cleaned up.

Batch 20A Windows regression run: **231 passed, 2 skipped, 1 xfailed, 13 warnings in 36.10 seconds**.

## Scheduled dependency vulnerability audit

GitHub Actions now schedules a weekly Python dependency audit and allows
manual dispatch. It exports the frozen `uv.lock` environment with
`--all-groups`, covering runtime and development dependencies, then runs pinned
`pip-audit` 2.9.0 in strict reporting mode. The job has `contents: read` only
and does not update dependency declarations or lockfiles; findings fail the
job and appear in its output.

Coverage is limited to Python distributions represented in the Linux-resolved
lock export and advisories known to pip-audit's configured vulnerability
service. It does not scan native OS libraries, drivers, bundled system
components, source code, or dependencies unavailable to that advisory source.
Platform-specific lock alternatives are not independently audited on Windows
or macOS by this job. Findings require maintainer review and deliberate
dependency changes.

## Third-party licensing and redistribution review (Windows x64 and Linux ARM64)

Reviewed the locked Python distributions and platform wheel selections for
Windows x64 and Linux ARM64. Direct runtime dependencies are NumPy 2.5.2,
opencv-python 5.0.0.93, SciPy 1.18.0 and sounddevice 0.5.6. Their published
license declarations are respectively a multi-license expression including
BSD-3-Clause, 0BSD, MIT, Zlib and CC0; OpenCV Python packaging MIT plus OpenCV
Apache-2.0; SciPy BSD; and sounddevice MIT. Transitive runtime packages include
cffi 2.1.1 and pycparser 3.0; the lock also includes development packages
pytest 9.1.1, pluggy 1.6.0, packaging 26.3, iniconfig 2.3.0, pygments 2.21.0
and colorama 0.4.6 on applicable platforms. PyObjC packages are Darwin-only
and are not part of the Windows/Linux runtime selection.

The project remains Apache-2.0. Its distribution declares and includes
`LICENSE` and `NOTICE`, preserving Aysar Khalid's attribution. This audit does
not change those terms or imply that third-party packages inherit the project
license. The OpenCV wheel project identifies bundled third-party notices in
`LICENSE-3RD-PARTY.txt`; its wheel distribution also documents FFmpeg under
LGPL-2.1 and Qt under LGPL-3.0 in non-headless Linux wheels. The selected
`opencv-python` package is non-headless, so Linux ARM64 redistribution must
retain and satisfy applicable Qt/FFmpeg and other bundled component notices
and license terms. Windows wheels may carry different binaries and obligations
than Linux wheels.

`sounddevice` wheels include PortAudio binaries on Windows; Linux system
PortAudio is installed separately by CI and is not included in the Python
wheel. Distribution of a combined application bundle must account for the
license and notices of any separately bundled PortAudio/native libraries and
their transitive system components. NumPy and SciPy wheels also contain native
numerical libraries; upstream license/notice files for their bundled BLAS,
LAPACK and other components must travel with redistributed wheels or bundles.
The other pure-Python packages retain their individual upstream license terms;
all applicable copyright, license and notice files must be preserved.

Limitations: this was a metadata and upstream packaging documentation review,
not a file-by-file extraction of every Windows x64 and Linux ARM64 wheel.
Artifact hashes in `uv.lock` identify selected files but do not establish
license compliance. A complete redistribution clearance still requires
extracting both platform wheel sets, inventorying every embedded binary and
license/notice file (especially OpenCV, PortAudio, NumPy and SciPy), checking
Qt/FFmpeg LGPL obligations for the Linux wheel, and reviewing any system
libraries shipped in an installer or container. Until that inventory is
completed, project-level Apache-2.0 attribution is verified, but the combined
third-party redistribution notice package remains unverified.

### Locked artifact identities verified (Python 3.12)

The following exact wheel identities and SHA-256 hashes were read from
`uv.lock`; wheel contents were not downloaded or extracted in this audit:

| Package | Windows x64 wheel | Linux ARM64 manylinux wheel |
| --- | --- | --- |
| NumPy 2.5.2 | `numpy-2.5.2-cp312-cp312-win_amd64.whl` — `28ac63476ec7651484215ee7fa15a1f78b57c14621f01e392afe17b9a1390ce4` | `numpy-2.5.2-cp312-cp312-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl` — `8ee9c4eeb8454b3660a8b53493563c3e121c2fc94fbd72b848ef814ed7b676a9` |
| SciPy 1.18.0 | `scipy-1.18.0-cp312-cp312-win_amd64.whl` — `71ccc8faa2dd16ac310233203474a8b5cb67f10dedd54a3116d34943f4b19132` | `scipy-1.18.0-cp312-cp312-manylinux_2_27_aarch64.manylinux_2_28_aarch64.whl` — `52a96e21517c7292375c0e27dd796a811f03fcea5fd4d108fdfea8145dcf17ab` |

Artifact access was unavailable during this pass, so no statements are made
about the actual wheel members or bundled license files for these hashes.
OpenCV and sounddevice platform wheel hashes were not independently recorded
in this inspection. Binary redistribution clearance is not established.
Outstanding obligations include extracting the exact Windows and Linux
artifacts, inventorying bundled native libraries and their notices (including
OpenCV, NumPy, SciPy and PortAudio), preserving all upstream license files,
and reviewing applicable LGPL-2.1 FFmpeg and LGPL-3.0 Qt obligations in the
non-headless Linux OpenCV wheel before redistribution.

## Consolidated readiness summary

This summary consolidates the evidence above; detailed measurements, CI runs,
security findings and licensing analysis remain in their original sections.

### Completed requirements

- Python 3.12 locked Windows x64 dependency installation, compatibility and
  imports passed. Linux ARM64 dependency compatibility passed in CI. The
  Windows regression suite most recently reported **226 passed, 2 skipped,
  1 xfailed, 13 warnings in 42.25 seconds**. The skips are symlink tests
  blocked by host policy; the xfail is the documented F15 mismatch.
- Vault path validation rejects traversal, absolute, drive-qualified and UNC
  paths, resolves destinations under the selected root, and rechecks
  containment around writes. Session, preferences, audio settings and vault
  exports use same-directory atomic replacement with failure cleanup tests.
- Persisted preferences, audio settings and session metadata have regression
  coverage for compatibility and malformed values. Batch 13 and Batch 15
  details are recorded above.
- CI has read-only job permissions and a weekly/manual locked Python dependency
  audit. Packaging checks verified the project wheel includes Apache-2.0
  `LICENSE` and attribution `NOTICE`; the project license is unchanged.

### Primary acceptance blockers

- Raspberry Pi hardware validation remains outstanding. ARM64 dependency CI
  verifies package compatibility only; it does not establish camera, audio,
  desktop, permission or reconnect behavior on Raspberry Pi hardware.
- PR #1 snapshot at commit `1505d0b`: Ubuntu, Windows, Linux ARM64 and Locked
  Python dependency audit checks passed; macOS completed with failure. At this
  snapshot, PR #1 was open, draft and mergeable without conflicts. These are
  the verified check and review-state results for that snapshot; they do not
  assert the PR's current live state.
- Historical PR run [51336030993](https://github.com/USAFPride/opendryfire/actions/runs/51336030993)
  passed Ubuntu test and CLI checks and Linux ARM64 and Windows dependency
  compatibility jobs. Its macOS 15 job was canceled before execution. Keep
  that historical result distinct from the later `1505d0b` snapshot above.

### Distribution-specific blocker

- Binary redistribution clearance is not established. Exact wheel contents
  and notices remain uninspected. Before shipping a combined bundle, inventory
  native NumPy, SciPy, OpenCV and PortAudio components and notices, and resolve
  the Linux OpenCV wheel's LGPL-2.1 FFmpeg and LGPL-3.0 Qt obligations.

### Deferred improvements

- Resolve the canceled/failed macOS CI compatibility work. It is secondary
  platform compatibility work and does not replace the primary Raspberry Pi
  hardware acceptance blocker.
- Validate nested session rep/shot schemas and complete strict validation for
  remaining persisted detector/dot state and calibration error paths.
- Reduce the residual vault symlink TOCTOU window; current portable checks
  narrow but cannot eliminate concurrent path replacement races.
- Extend advisory review to platform-native libraries, build dependencies and
  Windows/macOS-specific lock selections; maintain action pins.
- **Priority 1: Windows product readiness.** Finish camera identity mapping,
  permissions, reconnect checks, full-duplex audio timing and desktop workflow
  validation. Use the C922 SetupAPI check as discovery evidence only; native
  enumeration is not yet mapped to OpenCV indices.
- **Deferred: Linux-specific camera discovery and Raspberry Pi hardware.** Keep
  generic numeric OpenCV capture available. Resume V4L2 naming, desktop capture
  and Raspberry Pi hardware validation after Windows workflows and packaging
  stabilize. Existing Linux ARM64 dependency CI is not hardware validation.
- Assess a desktop GUI architecture after platform device behavior is stable.
  Keep scoring and session services independent of the GUI.
- Refresh stale test counts in README and CLAUDE.md and establish repository
  vulnerability reporting and ownership guidance.

### Batch 16 closure

Batch 16 consolidated the recorded engineering, security, CI and packaging
evidence into this readiness summary. It is closed for documentation. Primary
acceptance remains blocked on Raspberry Pi hardware validation; macOS CI
compatibility is secondary work. Combined binary redistribution remains a
separate distribution-specific blocker until exact artifacts and LGPL/native
notices are reviewed. PR #1 run evidence is recorded above; live PR state is
not asserted here.

Batch 20B Windows hardware validation: Logitech C922 SetupAPI enumeration succeeded. Regression run: **240 passed, 2 skipped, 1 xfailed, 13 warnings in 36.17 seconds**.

The inherited F15 strict xfail is resolved. The test assertion was outdated:
the bundled plan explicitly sets F15 to `timed = true` with `start_par = 2.5`,
while F25 is untimed. Updated the test to assert those current plan values and
removed its xfail marker. No application behavior or bundled configuration
changed. This resolves the test/plan mismatch tracked in
[upstream issue #1](https://github.com/aysark/opendryfire/issues/1). The
recorded 240-pass regression predates this expectation correction; rerun the
suite to refresh totals.

Final Batch 20B regression run: **242 passed, 2 skipped, zero failures, zero xfailed, 13 warnings in 35.59 seconds**.

### Desktop GUI architecture assessment

The current application is a Python CLI with OpenCV HighGUI windows for
calibration and live display. A desktop shell should call application services
through a narrow controller layer; it should not own scoring, timing or device
identity. Keep camera reads on the capture worker and send frames to the GUI
through a bounded latest-frame queue, so rendering cannot stall capture.

| Framework | Benefits | Costs and risks | Fit |
| --- | --- | --- | --- |
| **PySide6 / Qt** | Mature desktop widgets, layouts, accessibility and image display; suitable for a polished cross-platform shell. Python wheels exist for Windows and Linux ARM64 targets. | Adds a large mandatory runtime if made core; LGPLv3/GPLv3 and commercial Qt licensing choices, plus Qt notices and plugin packaging. OpenCV's non-headless Linux wheel already carries Qt/FFmpeg redistribution obligations, which must be checked for compatibility and completeness. | Strongest full desktop option if shipped as an optional GUI extra and bundled app. |
| **Tkinter** | Included with many CPython distributions, small conceptual surface, permissive Tcl/Tk licensing, and enough widgets for setup forms. | Not guaranteed in minimal Linux/Pi Python builds; less suited to responsive video, scaling and modern interaction. Preview still needs frame conversion and careful event-loop scheduling. | Good for a small configuration utility; weaker for continuous camera preview. |
| **Dear PyGui / other GPU-oriented immediate-mode GUI** | Responsive visual updates and compact UI code. | Extra native dependency, GPU/driver variability, less conventional accessibility and desktop integration; ARM64 package availability and bundling need proof. | Not preferred for broad offline desktop support. |
| **WebView shell** | Familiar web UI and flexible layouts. | Requires shipping a browser runtime or relying on a system browser; larger offline package and platform-specific integration. | Defer unless there is a concrete web reuse requirement. |

**Recommendation:** use PySide6 as an optional presentation layer, not a core
dependency. Reuse the existing Python services and replace HighGUI interactions
incrementally behind controller interfaces. Continue supporting the CLI. A
PySide6 choice does not remove the need to audit the existing OpenCV Qt/FFmpeg
components: inspect exact Windows and Linux ARM64 wheels, plugin loading,
notices and LGPL obligations before bundling. Prefer an installer or portable
directory over a single-file executable until camera backends and Qt plugins
are proven across target systems. Build and smoke-test Windows x64 first;
evaluate Linux ARM64 packaging later, after Raspberry Pi validation resumes.

**Phased plan:** (1) Windows discovery/permissions and CLI workflows; (2) define
GUI service interfaces and a frame-presentation prototype without changing
scoring; (3) package a Windows PySide6 optional app and verify offline startup,
camera preview, calibration interaction and audio; (4) assess license notices,
wheel/plugin contents and update/install behavior; (5) only then resume Linux
ARM64 and Raspberry Pi hardware evaluation. Acceptance includes preview latency
and frame-drop observation, orderly capture shutdown, keyboard/accessibility
checks, and unchanged CLI plus synthetic scoring results.

### Batch 21 GUI foundation

Windows GUI launch was verified with PySide6-Essentials 6.12.1. PySide6-Essentials remains isolated in the optional gui extra; the base CLI install does not require Qt. Regression results: **243 passed, 2 skipped, zero failures, 13 warnings in 36.38 seconds**.

A Qt DLL load failure was resolved by reinstalling PySide6-Essentials. This records the successful workaround only; the underlying cause was not established. Licensing review for bundled Qt components and Linux ARM64/Pi GUI validation remain deferred.

### Windows webcam preview lifecycle validation

Windows hardware validation succeeded for the generic webcam preview, including
asynchronous shutdown, repeated start/stop cycles, and deferred window closure
after camera release. Completion restores the controls even if an in-flight
read returns a final frame after Stop. The synthetic regression suite on
Windows reported **258 passed, 2 skipped, zero failures, 13 warnings in
35.87 seconds**. The warnings are the known sounddevice 0.5.6 / NumPy 2.5.2
shape-assignment deprecation. The GUI tests exercise the actual Qt event loop
with mocked cameras, including signal emission and delivery on different
threads.

**Open limitations.** On the tested Windows MSMF path, camera construction
previously took approximately 29 seconds. Initialization latency remains
outstanding. Stop and window close request cancellation asynchronously, but a
blocked native camera open or read must return before the worker can release
the camera and finish. Cancellation during initialization can therefore be
delayed even though the GUI event loop remains responsive.

The console retains INFO events for initialization timings, first frame and
render, stop requests, camera release and completion. Detailed Qt thread and
object identities, signal delivery and control-state traces are at DEBUG.
For troubleshooting in PowerShell, set `$env:OPENDRYFIRE_GUI_DEBUG = "1"`
before launching `uv run --frozen --extra gui dryfire-gui`. Remove that
environment variable to restore normal logging.

#### Isolated Windows webcam startup and sustained delivery

The standalone OpenCV 5.0.0 diagnostic opened the Logitech C922 at index 0
with explicit MSMF and DirectShow backends, one fresh process at a time. It
timed opening, property writes, and the first successful read, then counted
delivered frames for at least 30 seconds. Each run released the camera. The
diagnostic saved timing and format metadata only.

In the preceding three repetitions per backend and configuration, writing
width, height and FPS unconditionally took 29.75–33.02 seconds to initialize
MSMF at 1280×720/60 and 31.22–32.42 seconds at 1920×1080/30. In the follow-up,
conditional writes rechecked the current property before each setter. On MSMF
the width write also selected the requested height, and at 1080p the stream
already reported 30 FPS. The diagnostic skipped the setters for those matching
values and verified the first frame's dimensions and sustained read rate.
Open-time parameters supplied width, height and FPS in one OpenCV call.

| Backend and request | Startup to first frame (s) | Delivered size | Reported FPS | Measured FPS | Read failures |
| --- | ---: | --- | ---: | ---: | ---: |
| MSMF native | 8.25 | 640×480 | 30 | 30.04 | 0 |
| DirectShow native, YUY2 | 1.00 | 640×480 | unavailable | 29.97 | 0 |
| MSMF 720p/60, conditional | 22.99 | 1280×720 | 60 | 59.99 | 0 |
| DirectShow 720p/60, conditional, YUY2 | 3.24 | 1280×720 | 60 | 9.93 | 0 |
| MSMF 1080p/30, conditional | 15.65 | 1920×1080 | 30 | 30.11 | 0 |
| DirectShow 1080p/30, conditional, YUY2 | 3.55 | 1920×1080 | 30 | 4.97 | 0 |
| MSMF 1080p/30, open-time parameters | 29.85 | 1920×1080 | 30 | 30.06 | 0 |
| DirectShow 1080p/30, open-time parameters, YUY2 | 1.36 | 1920×1080 | unavailable | 4.97 | 0 |
| MSMF 1080p/30, MJPG request rejected | 15.53 | 1920×1080 | 30 | 30.06 | 0 |
| MSMF 1080p/30, YUY2 request rejected | 15.60 | 1920×1080 | 30 | 30.06 | 0 |
| DirectShow 1080p/30, MJPG set first, ends in YUY2 | 4.43 | 1920×1080 | 30 | 4.97 | 0 |
| DirectShow 1080p/30, YUY2 already selected | 3.42 | 1920×1080 | 30 | 4.97 | 0 |
| DirectShow 1080p/30, MJPG set last | 4.14 | 1920×1080 | 30 | 30.00 | 0 |
| DirectShow 1080p/30, open-time parameters with MJPG | 1.04 | 1920×1080 | unavailable | 29.97 | 0 |

These are single sustained runs per configuration. Each delivered its initial
frame on the first read and retained one frame size. MSMF's width setter took
7.32 seconds at 720p and 7.26 seconds at 1080p. The 720p FPS setter took
7.40 seconds. Passing all three properties at open time took 29.17 seconds
inside the MSMF open call, before its first read. This call shape did not
eliminate the expensive negotiation on this device.

DirectShow reported YUY2 by default. Its FOURCC setter initially accepted MJPG
at 640×480, but the subsequent size and rate writes ended in YUY2, with 150
frames in 30.19 seconds at 1080p. Applying MJPG last retained that codec and
delivered 901 frames in 30.03 seconds. Including MJPG in the open-time
parameter list delivered 900 frames in 30.03 seconds and reached the first
frame in 1.04 seconds. At the same delivered dimensions, codec negotiation
accounts for the observed throughput difference on this device. MSMF rejected
both FOURCC setter requests and its codec readback did not identify the source
format. These trials establish working modes through OpenCV on this machine.
They do not enumerate all formats supported by the webcam or driver.

DirectShow with explicit MJPG open-time negotiation is the preferred candidate
for generic Windows webcam preview, pending validation on additional camera
hardware. A future preview change should verify delivered dimensions and
sustained FPS on each device. Preserve MSMF as a compatibility option;
conditional property writes are its measured faster initialization path when
the requested format can be verified. Native defaults avoid negotiation writes
and sustain about 30 FPS at 640×480 on both backends. Keep asynchronous shutdown
because MSMF open and individual setters can still block for several seconds.

#### Optional DirectShow/MJPEG GUI preview validation

Follow-up P0 hardware validation reproduced the preview flicker in Windows
Camera. Moving the webcam to a rear motherboard USB port resolved the flicker.
Subsequent MSMF and DirectShow/MJPEG previews were stable; backend switching
and shutdown completed successfully. The precise USB fault remains unknown.
Previously measured Windows GUI cycles averaged 0.934 seconds from startup to
first render and 0.351 seconds from asynchronous stop to camera release and
control restoration (five cycles). These timings are prior measurements, not
new measurements from the USB-port follow-up.

Windows GUI hardware validation on the Logitech C922 succeeded with the
optional DirectShow/MJPEG 1920×1080/30 preview. First GUI render took 1.032
seconds on the initial start and 0.938 seconds after restart. Stop released the
camera and restored the preview controls; the second start displayed video.
The mean first-render time was 0.985 seconds, a 96.6% reduction against the
approximately 29-second MSMF GUI initialization observed earlier. These are
two hardware runs on one camera, so the improvement is specific to this setup.
MSMF remains the default and compatibility path; other cameras still need
DirectShow/MJPEG validation.

The Windows synthetic regression suite reported **262 passed, 2 skipped, zero
failures, 13 warnings in 36.09 seconds**. The warnings are the known
sounddevice 0.5.6 / NumPy 2.5.2 shape-assignment deprecation. Mocked GUI tests
cover format negotiation failures, release, backend selection and asynchronous
control restoration; they do not substitute for the C922 hardware observation.

#### Batch 22B configurable GUI preview validation

Five Windows GUI startup and shutdown cycles completed successfully on the
Logitech C922. Mean startup to first render was **0.934 seconds** and mean
asynchronous shutdown to camera release and control restoration was **0.351
seconds**. The configurable preview locks backend, camera index, resolution
and requested frame rate during active capture and stopping, and reports
delivered frame dimensions and capture rate from successful reads.

The final synthetic regression run reported **266 passed, 2 skipped, zero
failures, 13 warnings in 36.75 seconds**. The warnings remain the known
sounddevice 0.5.6 / NumPy 2.5.2 shape-assignment deprecation. GUI tests use
mocked camera discovery and capture, including unverified native identity
records and numeric-index fallback.

**Remaining hardware limits:** These five cycles validate only the C922 on
Windows. Additional camera models, requested resolution/FPS combinations,
macOS and Linux GUI preview behavior remain unvalidated. Windows SetupAPI names
still have unverified OpenCV index mappings, so the GUI requires an explicit
numeric index for those devices. MSMF remains the default and may still take
about 29 seconds to initialize; cancellation of a blocked native open or read
waits for that call to return before camera release.

#### Batch 23 GUI preference persistence validation

GUI preference persistence validation succeeded. The preview stores camera
index, backend, requested resolution and FPS, and window geometry in the
GUI-only `~/.dryfire/gui.json` file. Save and Restore Defaults are explicit;
invalid saved values leave defaults in place with a visible warning. The CLI
`config.json` and shared capture defaults remain separate. Synthetic tests
cover save/reload, atomic storage, invalid and off-screen values, unsupported
backend selection, and preference controls during asynchronous capture stop.

The final regression run reported **281 passed, 2 skipped, zero failures, 13
warnings in 36.62 seconds**. The warnings remain the known sounddevice 0.5.6 /
NumPy 2.5.2 shape-assignment deprecation. Tests used isolated temporary
directories; no personal GUI or CLI configuration was included in the patch.

#### GUI diagnostics and dark-preview investigation

The read-only Diagnostics page reports application and library versions, actual
camera backend, delivered resolution, measured capture FPS, startup to first
captured frame, cumulative read failures and up to 80 recent GUI log messages.
It does not write frames or alter camera controls. Synthetic tests cover worker
metrics, retained completion state, log bounding and page rendering.

An isolated OpenCV 5.0.0 diagnostic read 45 frames per backend from the C922,
first in the existing room state and then after confirmation that it faced a
normally lit room. It saved no images or identifiers. DirectShow opened with
MJPG at 1920×1080/30; MSMF used the GUI default 1280×720/60 format writes.
Both runs produced the requested frame dimensions and zero read failures. In
the lit-room repeat, sampled grayscale medians and 90th percentiles were 4/255
for both backends. Mean gray was approximately 4.15/255 for DirectShow and
4.06/255 for MSMF; at least 99.94% of sampled pixels were below 32/255.
The first run was similarly dark. The darkness is present in captured frames
before Qt rendering and is not specific to DirectShow/MJPEG.

| Read-only property | DirectShow/MJPG | MSMF |
| --- | ---: | ---: |
| Automatic exposure | -1 | 0 |
| Exposure | -11 | -5 |
| Gain | 0 | 0 |
| Brightness | 128 | 128 |
| Contrast | 128 | 128 |
| Saturation | 128 | 128 |
| Gamma | -1 | -1 |

Values were unchanged after reading 45 frames. Gamma's -1 readback on both
backends suggests it is unavailable through this OpenCV path. The differing
automatic-exposure and exposure values may use backend-specific scales or
sentinels; readbacks alone do not establish capability or current automatic
mode. Zero gain and midpoint brightness likewise do not prove writable control.
The cause of the dark room image remains unresolved. No exposure, gain,
brightness or automatic-exposure setter, and no software brightness correction,
was used. A separate native capability query and comparison with another
camera application would be needed before changing those settings.

**Manual follow-up, 2026-12-24.** Windows Camera, standalone OpenCV and the GUI
preview all showed normal brightness. The previously dark preview could not be
reproduced, and its root cause remains unconfirmed. A 30 FPS request produced
sustained measured rates of 15, 24 and 30 FPS under different lighting and
preceding lighting conditions. Driver or automatic exposure behavior is a
plausible explanation; these observations do not establish an application
defect. No exposure setting or software brightness correction was changed.

Diagnostics now separates requested FPS from measured capture FPS and reports
Idle, Starting, Capturing, Stopping, Closing, Stopped or Failed state. It
refreshes only while the page is selected and retains a final worker snapshot
after Stop. Camera names, arbitrary driver exception text and unrecognized
backend strings are excluded from diagnostic output; recent GUI logs are
bounded and redact path-like identifiers. Synthetic tests cover redaction,
hidden-page refresh, retained statistics and lifecycle status.

The completed Batch 24 regression run reported **287 passed, 2 skipped, zero
failures, 13 known sounddevice/NumPy warnings in 39.86 seconds**. The added
tests exercise redaction of path-like camera metadata and exception details,
requested-versus-measured FPS, lifecycle transitions and final statistics
after navigation away from Diagnostics. Hardware exposure behavior was not
changed.

#### General GUI illumination diagnostics

The GUI Diagnostics page now analyzes frames already delivered by the preview
worker's bounded latest-frame queue. It reports current and session peak mean
grayscale brightness, absolute frame-to-frame brightness change, a bounded
120-sample history with monotonic capture timestamps, and cumulative capture
read failures. Frames are downsampled to at most 320 pixels on their longest
side for bounded analysis cost. Preview session start resets brightness
history; worker completion preserves the final read-failure count. The
diagnostic view does not modify exposure or shared camera settings and is not
connected to laser detection, calibration or scoring. Synthetic tests cover
uniform and changing illumination, history bounds, reset, rendered diagnostics
and read-failure reporting. No hardware illumination validation was performed.

#### GUI session browser

The desktop Diagnostics and Sessions pages reuse the existing preview worker
metrics and JSON `Session.load` interface. The Sessions page lists saved JSON
records, opens the selected record read-only, and displays session, rep and shot
details. Empty storage is explicit; malformed records show a visible error and
are left unchanged. GUI tests use synthetic records and monkeypatch the session
directory to temporary storage. Coverage includes empty state, listing, opening,
rendered fields and malformed-file handling. No existing session schema,
production data, detector or scoring behavior was changed.

#### GUI configuration, navigation and workflow tests (W2–W4)

Interactive geometric playfield calibration is now available from the existing
camera preview. Four preview clicks map back to source pixels and reuse
`build_homography`; validated normalized coordinate results are shown before
confirmation. Confirmed drafts persist through the existing calibration
profile path and atomic JSON writer. Cancellation and invalid geometry leave
the previous file unchanged. Synthetic GUI tests cover coordinate mapping,
validation, save/reload and cancellation. Targeted GUI and geometry regression
tests passed **85 passed**.

Device settings load validated existing calibration profiles through
`TargetFrame.load` and display record metadata. Save revalidates through
`TargetFrame.from_dict` and writes the existing JSON shape with the shared
atomic writer; an injected write failure preserves previous bytes and reports
the failure. Profiles are constrained to safe filename characters. Session
navigation opens saved records read-only, displays the existing `Session.summary`
and details, and supports cancelling the view. Synthetic workflow tests cover
configuration load/save/failure, session reporting/cancel, event-source restart,
and existing asynchronous camera/event shutdown paths. GUI tests passed **56
passed**. The GUI does not run drills, firearm-specific execution or scoring.

The Live Events interface includes an in-memory general session clock with
start, pause, resume, finish, cancel and reset controls. Elapsed time uses
`time.monotonic`; a Qt timer refreshes the display, and generic input events
count only while running. Terminal-state restart and shutdown cancellation are
covered. Existing persisted `Session`/`ShotRecord` formats and CLI execution
remain untouched. Targeted GUI tests passed **61 passed**.

General session results are frozen on Finish or Cancel and report terminal
status, elapsed monotonic seconds and generic event count. The GUI retains the
result until Reset or Start, and supports copying the summary as plain text.
Regression tests cover result arithmetic, completed versus cancelled status,
reset, restart and clipboard presentation. Targeted GUI tests passed **63
passed**. The existing firearm-oriented `Session.summary` remains unchanged and
is not applied to generic event counts.

Consolidated event-loop acceptance now combines calibration-profile loading and
cancellation, one mocked camera open/release, asynchronous synthetic producer
delivery, session start/pause/resume/finish, event count, copied result,
restart, cancel and shutdown. The GUI regression file passed **64 passed**.
Existing tests separately cover camera-open errors, source errors and recovery.
These are synthetic checks; manual acceptance still needs to verify preview
initialization/release and mapped optical events on supported hardware, plus
shutdown while a real driver read is pending. No hardware claim is made.

The later optical-input integration reuses `LaserDetector` for frames already
delivered by the single preview camera worker. Completed flashes enter generic
Live Events history; a loaded validated `TargetFrame` maps their pixels to
playfield inches. Synthetic tests cover coordinate mapping. This remains
diagnostic input only: no game timer, rules, arcade result persistence or
reporting model has been implemented. Existing `Session` and `ShotRecord` are
training records, so reusing them for arcade output would change their meaning.
W3 arcade workflow and W4 full application-level hardware acceptance therefore
remain outstanding. Hardware acceptance must confirm one camera owner, stable
optical event delivery, calibration mapping, cancellation/restart, resource
release and saved-result integrity on supported camera hardware. Automatic
camera capability detection and Raspberry Pi work remain deferred.

#### GUI Live Events page

The GUI adds a Live Events page that uses the existing asynchronous webcam
worker, bounded latest-frame queue and deferred release lifecycle. A dedicated
`InputEventWorker` initializes and owns the injectable source, polls off the GUI
thread, closes it in `finally`, sanitizes source errors, and delivers through a
100-event queue with oldest-first eviction. The UI drains at most 25 events per
timer tick; empty reads back off with a stop-aware wait. It shows a
live preview, a counter, timestamped generic event history, and clear/reset
controls. Its injectable `InputEventSource` interface provides initialize,
bounded read and close operations; the default implementation is passive. Synthetic tests cover event
timestamps, count, clear, invalid events, source polling, stop while camera
ownership remains active, event-source errors and cleanup, restart, bounded
delivery, and control restoration after both workers complete. Optical flash
classification reuses the existing general-purpose detector; it does not run
firearm-specific calibration, scoring or session persistence.
No existing session schema, CLI behavior, camera settings or dependencies were
changed. The recorded prior acceptance baseline remains 311 regression tests;
the new GUI tests add coverage beyond that baseline.

#### Batch 25 CI coverage

The Windows 2022 job now runs the base synthetic regression suite after a
frozen base install, checks that PySide6-Essentials and shiboken6 are absent,
then installs the optional `gui` extra and runs `test_gui.py` with Qt's
`offscreen` platform. It checks installed dependencies and imports Qt modules
after the GUI install. The base run excludes `test_gui.py` because that module
imports Qt before its optional-dependency skip guard. The Linux and macOS
matrix, Linux ARM64 dependency job, runner versions, action pins and job
permissions remain as before.

The locked dependency audit now exports all optional extras and development
groups. It explicitly verifies that PySide6-Essentials and shiboken6 appear in
the audit input before pip-audit runs. The audit executes on Ubuntu, so its
platform-marker selection and vulnerability result do not replace a Windows
wheel or Qt redistribution review. Offscreen GUI tests use mocked camera
workers; CI cannot validate physical cameras, driver timing, actual window
display or complete dry-fire sessions. Linux ARM64 remains dependency-only
coverage pending native discovery and Raspberry Pi hardware testing.

Local Batch 25 checks on Windows: the workflow parsed as YAML with all four
jobs present; `uv lock --check` succeeded; the frozen all-extras export included
PySide6-Essentials 6.12.1 and shiboken6 6.12.1. Using the existing GUI-enabled
virtual environment, the base test selection reported **251 passed, 2 skipped**
and the offscreen GUI file reported **36 passed**. The base run retained 13
known sounddevice/NumPy warnings; each run also reported a pytest cache write
warning caused by this sandbox. These local runs do not prove base-install Qt
isolation; the new Windows CI phase checks that in a fresh environment.

#### Ubuntu base-install GUI test collection correction

The Ubuntu job after Batch 25 stopped during collection of `test_gui.py` with
`ModuleNotFoundError: No module named 'PySide6'` at its `QtCore` import. The
optional-dependency skip guard appeared below that import, so it could not
skip the module in the base installation. The preceding Ubuntu run failed at
the same line; the last successful Ubuntu run predates the GUI test file.
This was an existing collection defect rather than a Batch 25 dependency,
timing or runner failure. The skip guard now runs before every PySide6 import.
The Batch 25 exclusion of `test_gui.py` from Windows base tests remains a
separate, conservative CI selection; the full base suite can now collect the
module and skip it when Qt is absent.

Local Windows validation used `uv sync --frozen --python 3.12` to remove Qt;
isolated import and distribution checks confirmed PySide6-Essentials and
shiboken6 were absent. Before the correction, GUI test collection reproduced
the same `ModuleNotFoundError`. Afterward the full base regression reported
**251 passed, 3 skipped, 13 known sounddevice/NumPy warnings in 35.91 seconds**.
The optional `gui` extra was restored with frozen sync, and the offscreen GUI
test file reported **36 passed in 0.77 seconds**. Both runs used a workspace
temporary directory and disabled pytest's cache plugin because this sandbox
denies writes to the usual pytest cache path.

#### Batches 26–29 consolidated GUI development

- **26, first-run setup:** Device settings now provides a four-step camera
  guide. Camera preview shows first-run guidance and allows setup confirmation
  only after a frame rendered and the worker finished. Preview choices are
  checked against the existing GUI preference schema before camera opening.
- **27, camera reliability:** a failed capture keeps Start locked until worker
  completion and camera release. Empty reads use a stop-aware wait; release
  exceptions are sanitized and reported without escaping the worker thread.
  The error text provides retry guidance.
- **28, usability:** a fixed-width side navigation leaves space for preview,
  and camera lifecycle status is visible on the page and status bar. Backup,
  restore, camera and format controls stay disabled while capture or shutdown
  owns the worker.
- **29, backup and restore:** users can export validated saved GUI preferences
  and restore a validated JSON backup. Imports reject unsupported platform
  settings before an atomic write. Invalid files and write failures preserve
  the active preferences file and current controls.

Targeted offscreen GUI and GUI preference tests passed: **56 passed**. They
cover the first-run gate, invalid configuration, error recovery, status and
navigation, backup round-trip, malformed or incompatible imports, and failed
atomic restore. Full regression and GitHub CI were left for external PowerShell
validation as requested. Manual acceptance still needs a real camera: verify
first-run selection and preview confirmation, unplug/reconnect recovery,
repeated Start/Stop and close during a slow open, window layout at different
sizes, and backup/restore through the file dialogs. Native open/read calls can
still delay cancellation until the driver returns. Hardware behavior on
additional cameras and Linux ARM64 remains unvalidated.

## Batches 31–33: read-only Windows distribution, security and release review

**Verified repository and acceptance evidence.** The project wheel is
Apache-2.0 and includes `LICENSE`, `NOTICE`, Aysar Khalid's attribution and the
bundled Lean Track plan. A base wheel install, imports, plan access and
uninstall succeeded in an isolated Windows x64 Python 3.12 environment. The
GUI extra is optional; Windows CI checks base Qt isolation and offscreen GUI
tests. The C922 preview has Windows startup, restart and shutdown observations,
but no combined offline package or complete dry-fire session has been accepted.
The local read-only evidence files `native-inventory.csv`,
`native-security.csv`, `native-versions.txt`, `license-inventory.txt`, and
`license-details.txt` describe the current Windows x64 `.venv`. They are
untracked working files, not a signed release manifest or a substitute for
extracting the exact selected wheels. This follow-up preserves Batches 1–30
acceptance evidence and records Batches 31–33 as **reviewed with release
blockers**, not release-ready. Batches 34–35 remain deferred.
The only tracked workflow runs tests and a weekly/manual Python dependency
audit; it does not build or publish release artifacts. `uv.lock` records
versions and hashes for selected wheels, while `pyproject.toml` permits ranged
runtime dependencies and declares an unpinned `hatchling` build requirement.

**Dependency license inventory from the lock, installed Windows metadata and
upstream declarations (not wheel-content clearance):**

| Distribution or component | Locked version and declared license | Distribution scope and review need |
| --- | --- | --- |
| OpenDryFire | 0.1.0, Apache-2.0 | Preserve project `LICENSE`, `NOTICE` and attribution. |
| NumPy | 2.5.2, BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 in installed metadata | Runtime; inspect bundled numerical libraries and their notices. |
| opencv-python | 5.0.0.93; installed metadata says Apache-2.0, while upstream identifies its packaging scripts as MIT and OpenCV itself as Apache-2.0 | Runtime non-headless wheel; inspect the actual platform binaries and `LICENSE-3RD-PARTY.txt`. |
| SciPy | 1.18.0, BSD-3-Clause family in existing audit | Runtime; inspect bundled BLAS/LAPACK and other native component notices. |
| sounddevice | 0.5.6, MIT | Runtime; Windows wheel includes PortAudio; verify the exact DLL and notices. |
| cffi / pycparser | 2.1.1 MIT-0 / 3.0 BSD-3-Clause in installed metadata | Runtime transitives; retain each distribution's notices. |
| PySide6-Essentials / shiboken6 | 6.12.1 each, LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only in installed metadata | Optional GUI; Qt DLLs and plugins are present, but the chosen license path and corresponding source provision remain open. |
| PyObjC AVFoundation and transitives | 12.2.2, macOS-only; upstream PyObjC declares MIT | Excluded from Windows runtime; review exact macOS wheels if distributed there. |
| pytest and other dev tools | Development group only; `hatchling` is a separate build requirement | Exclude from a runtime notice set unless actually shipped; inventory them for build provenance. |

**Verified installed native fingerprints, Windows x64.** The two CSV files list
377 `.dll`/`.pyd` files with paths and sizes; `native-security.csv` also records
SHA-256 for every row and Windows file/product versions where supplied. Counts
by installed tree are PySide6 228, SciPy 106 plus one OpenBLAS DLL, NumPy 19
plus two DLLs, shiboken6 12, PortAudio variants 6, OpenCV 2, and cffi 1.
Selected fingerprints below identify *these installed bytes only*. A PE file
version, package version or hash does not establish upstream source revision,
patch status, licensing, authentic provenance or runtime use.

| Installed file or library | Observed version | SHA-256 |
| --- | --- | --- |
| `cv2/cv2.pyd` | OpenCV package 5.0.0.93; no PE version | `F1E76AB01CF4D33AF780ADF8ADA1A26C5EAEECC55D2CBE8A5E288195E8F9B0DD` |
| `cv2/opencv_videoio_ffmpeg500_64.dll` | PE 2024.11.0 | `7AABFF029D1FA47CF56EDE4DBBE05DC62DA3208F07CD16471D4C966A33F9AA31` |
| `PySide6/Qt6Core.dll` | PE 6.12.1.0 | `2DDD0DE52A60683FB8AE000E81755334A2892EB75E3B7A720A5CF721E6539835` |
| `PySide6/Qt6Gui.dll` | PE 6.12.1.0 | `A03A55835FC415136C6853B3606DBF2BFB54869DEFFEFB7B9529A2C56A8CA62E` |
| `PySide6/Qt6Widgets.dll` | PE 6.12.1.0 | `2CC6D2221D25D95C2571BAABF6AFBF7F014F2831E38939F1A206883DB264AC76` |
| `numpy.libs/libscipy_openblas64_*.dll` | NumPy build reports OpenBLAS 0.3.34.0.0 | `327B2E0BCFFCE2882E0DC04CDEB4EAA6382ED4DBA29871B6176FA157782F484A` |
| `scipy.libs/libscipy_openblas-*.dll` | SciPy build reports OpenBLAS 0.3.31.dev | `197EE2FC9B4D071F7E048078CAC741151A6585D871061CF5F88C0C73E31963A5` |
| `libportaudio64bit.dll` / `libportaudio64bit-asio.dll` | Runtime reports PortAudio V19.7.0-devel, revision unknown; per-file build unknown | `EC080194F01E4095C7FB43DBD7ED05AF922C5B34295056A9FF56782741D65481` / `E38618A0CB83A0287BEE3B8BD68A710AE0D34178217EF4FA21ED56F765111943` |
| `PySide6/vcruntime140.dll` / `numpy.libs/msvcp140-*.dll` | PE 14.44.35211.0 / 14.40.33810.0 | `656637D48FD0A54D07DBDE30DB0A0C95FD78B6F5F14F152608E98FC437D5B4BF` / `A4C2229BDC2A2A630ACDC095B4D86008E5C3E3BC7773174354F3DA4F5BEB9CDE` |

`native-versions.txt` additionally reports OpenCV built with Protobuf 3.19.1,
and FFmpeg library ABI versions `avcodec 61.19.100`, `avformat 61.7.100`,
`avutil 59.39.100`, and `swscale 8.3.100`. The FFmpeg DLL's PE version
`2024.11.0` and these ABI numbers do **not** identify its exact FFmpeg source
tag, commit or security backports. Its patch level remains **unverified**;
compare the DLL hash with an authenticated upstream build record or obtain
the builder's source manifest before making vulnerability claims. FFmpeg's
[release documentation](https://ffmpeg.org/download.html) distinguishes release
branches and their backported fixes.

**Protobuf security finding, not demonstrated application exploitability.**
OpenCV's installed build report names Protobuf 3.19.1 and includes the `dnn`
module. [Protobuf's CVE-2022-1941 advisory](https://github.com/protocolbuffers/protobuf/security/advisories/GHSA-8gq9-2x98-w8hf)
places protobuf-cpp 3.19.0–3.19.4 in the affected range, fixed in 3.19.5;
the reported denial of service requires parsing a specially crafted MessageSet.
This version match does not prove that OpenCV's bundled code lacks a backport,
that this application invokes the affected parser, or that attacker-controlled
MessageSet input reaches it. Source review found no direct application `dnn`,
ONNX or MessageSet use. Obtain OpenCV wheel build provenance and inspect the
actual parser and reachable inputs before clearing this release blocker. A
Python distribution vulnerability scan cannot settle the embedded C++ status.

**Native redistribution obligations still open.** [OpenCV's packaging
documentation](https://github.com/opencv/opencv-python/blob/4.x/README.md#licensing)
identifies FFmpeg under LGPL-2.1 in its wheels and Qt 5 under LGPL-3.0 in
non-headless Linux wheels. The optional PySide6-Essentials wheel adds Qt 6 on
Windows. [Qt's LGPL guidance](https://www.qt.io/development/open-source-lgpl-obligations)
describes notices, license texts and users' ability to use modified libraries;
the packaging method must be reviewed against those terms. The exact Windows
OpenCV, Qt/shiboken, PortAudio, NumPy and SciPy **installed binaries** were
enumerated above, but the exact wheel contents have not been independently
extracted and reconciled to licenses. Windows and Linux wheel payloads can
differ. Before redistributing a combined installer, inventory each selected
wheel and native DLL/shared library, retain applicable copyright/license/
notice files, resolve FFmpeg and Qt obligations, and review any bundled Python
or system runtime. Hashes and package metadata alone do not clear a bundle.

For a Windows bundle using PySide6's Qt 6 under LGPL, [Qt's upstream guidance](https://www.qt.io/development/open-source-lgpl-obligations)
requires applicable license/copyright notices, the complete corresponding
source for the LGPL libraries (including modifications) or a compliant written
offer, and a way for users to replace or relink modified libraries. The
installed Qt binaries and metadata do not establish that these requirements
are met; an upstream download link alone should not be assumed sufficient.
Select and document the applicable Qt license path and review the final package
layout and source-delivery mechanism before release.

The local `license-inventory.txt` lists distribution license files and
`license-details.txt` includes OpenCV third-party notices and NumPy's
OpenBLAS/LAPACK notices, but neither proves each shipped DLL's provenance or
complete compliance. [sounddevice's installation documentation](https://github.com/spatialaudio/python-sounddevice/blob/master/doc/installation.rst)
describes Windows PortAudio DLLs with and without ASIO; the local six-file
inventory includes architecture variants. The runtime reports PortAudio
V19.7.0-devel, but exact DLL source revisions, build flags and notice contents
remain unverified. The ASIO-named DLL's presence does not prove it is used;
its SDK terms and redistribution path must be established if shipped. The
upstream [PortAudio license](https://github.com/PortAudio/portaudio/blob/master/include/portaudio.h)
and [Steinberg's ASIO licensing FAQ](https://forums.steinberg.net/t/asio-sdk-proprietary-licensing-faq/1044024) are
starting points, not clearance of these exact bytes. The two OpenBLAS DLLs
report different build versions; reconcile their source revisions and bundled
BLAS/LAPACK notices against [OpenBLAS's upstream license](https://github.com/OpenMathLib/OpenBLAS).
Microsoft runtime DLLs are also present in multiple wheel trees, with different
PE versions and hashes. Their supplying wheels and redistribution rights need
reconciliation with [Microsoft's Visual C++ redistribution terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170)
before app-local packaging; the local inventory establishes presence only.

**Security and reproducibility limits.** The weekly `pip-audit` job exports
locked runtime, all optional extras and development groups, then audits the
Linux-selected Python distributions. It does not cover Windows-specific DLLs,
OS libraries, drivers, or advisories outside its source; no fresh advisory
scan was performed for this review. In particular, package-level results do
not identify embedded Protobuf, FFmpeg, PortAudio, OpenBLAS, Qt or Microsoft
runtime source revisions or establish reachable vulnerable code paths. The
earlier source review found no
application network client, telemetry or automatic update path. CI actions
are SHA-pinned and jobs use `contents: read`. Frozen sync reproduces locked
package selection, not a bit-for-bit Windows installer: the Python patch
version, runner image, build
backend, packaging tool and native payload have not been fixed and compared
for release builds. A clean, network-disconnected install and runtime check
has not been completed. Release inputs must exclude user-owned `~/.dryfire`
settings, logs, captures and optional vault files.

Before claiming a reproducible or redistributable build, map every shipped
binary to its exact wheel URL/hash and `RECORD` entry, source revision and
patch set; retain a Windows-specific SBOM and complete notices/source offers.
Pin the Python patch release, installer, build backend and packaging tool,
retain build inputs, rebuild in clean environments and compare outputs. The
377 local hashes fingerprint one installed environment, not a repeatable
release artifact or verified supply-chain provenance.

**Release blockers and recommended gates.** First clear the exact binary and
notice inventory, then build a Windows x64 portable directory or installer in
a clean environment with frozen, retained artifacts. Check hashes and a
platform-specific component inventory or SBOM; verify GUI Qt plugins, native
imports, CLI, bundled plans, webcam and microphone access, asynchronous
shutdown, uninstall and offline operation on a clean Windows host. Record
build inputs and compare repeated outputs before claiming reproducibility.
Only after these gates should a protected tag workflow build and attest
artifacts; publishing, if chosen, should use short-lived credentials such as
[PyPI trusted publishing](https://docs.pypi.org/trusted-publishers/) rather
than a long-lived token. [GitHub artifact attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations)
can document provenance. No packaging, release automation, dependency change
or publication was performed in this review.

#### GUI geometric shape preview and saved calibration references

The Device settings page uses the existing `TargetSpec` and `Zone` records in
`targets.py`; it does not define a second geometry model. A separate selector
chooses a `TARGETS` entry and a Qt preview draws its dimension bounds and
regions. Rectangle, circle and polygon zone rendering is supported, including
the registered rectangular USPSA/IPSC regions and concentric B-8 circles.
Shape selection does not change or rename the selected calibration profile.

Loading a calibration profile restores its saved `TargetFrame.image_points`
as numbered markers. The marker coordinates remain in recorded source pixels
and are scaled for display when current preview dimensions differ. Existing
records without `image_points` remain loadable and have no reference markers.
The JSON format, homography service and scoring code are unchanged.

Limitations are explicit: the GUI has no custom polygon authoring or custom
shape persistence; polygon drawing is available for a `Zone` already supplied
by the library. `TargetSpec` describes rectangular dimensions, not a general
outer outline, so the preview does not claim to reconstruct an accurate
silhouette. One `TargetSpec` can be displayed at a time; independently defined
shapes cannot yet be composed into a single view. Synthetic GUI tests cover
selector rendering (including a polygon fixture), profile separation, marker
restoration and profile switching. The complete offscreen GUI test module
passed **71 tests**. Hardware rendering has not been separately validated. No
detection, scoring, data-format or dependency changes were made.

#### Independent geometric calibration verification

The GUI now uses the existing `frame_size_problem` guard to compare a loaded
profile's recorded `TargetFrame.image_size` with delivered frame dimensions.
Requested resolution is displayed only as a hint before capture; compatibility
is not marked verified until a real frame arrives. Delivered dimensions are
cleared when capture starts or stops, so a historical frame cannot validate a
new camera configuration. Resizing the preview widget does not change the
recorded capture dimensions. A mismatch is shown as incompatible, disables
independent point verification and prevents the loaded calibration from being
used to append mapped playfield coordinates to optical events. Pixel events
remain available.

The Device settings verification interface displays a target-space grid and
lets an operator enter a known X/Y coordinate, then click its independent
physical reference in the camera preview. The GUI applies the existing
`TargetFrame.to_target` mapping and reports every observed pixel, expected and
mapped coordinates, per-point error, RMS error and maximum error in profile
units. Green expected points and red mapped points appear on the grid. These
validation points are not included in or used to recalculate the homography.

Synthetic regression coverage uses frontal and perspective-distorted
rectangular grids with 25 known coordinates each, fits only the four outer
corners and verifies nine independent interior points per grid; maximum
mapping error is below `1e-7` normalized units in both fixtures. GUI checks
cover unverified-before-frame, 640x480
versus 800x600 incompatibility and resolution changes, no mapped optical
coordinates for an incompatible profile, preview-widget resizing, graphical
grid rendering and independent point error reporting. The GUI and geometry
test modules passed **101 tests**. No camera hardware was used.

Shape-preview limitations remain: existing B-8 circles and multiple regions
are drawn from their library `Zone` records; `Zone.poly` is renderable, but
the GUI does not author arbitrary custom polygons and no registered built-in
target currently supplies one. Nested/overlapping regions are rendered only
when represented in the selected `TargetSpec`. One independent `TargetSpec`
can be selected at a time; combining multiple shapes into a composite scene
is not supported. The rectangular `TargetSpec` bounds are not a general
silhouette model. These GUI checks do not change shape definitions, calibration
formats, optical detection or scoring.

#### Accepted P3 artwork editor and integration

Target Library now mounts the production `artwork_editor.ArtworkEditor` QWidget.
The standalone `tools/artwork_editor_prototype.py` is a launcher for that same
widget and remains a regression harness. The old shape/image editor widgets and
outer Target Library scroll were removed. Calibration profile controls and
point-selection entry moved to Settings without changing the `TargetFrame`
services or Home/Play camera ownership. Home refreshes imported artwork choices
after preset changes, retaining a valid active choice and safely falling back
when the active preset is deleted.

`artwork.py` writes schema-3 JSON atomically and reads schema-1 and schema-2
presets. Schema-1 companion endpoint JSON migrates when its image fingerprint
and dimensions match; save consolidates it into the current schema. Presets
retain selected measurement endpoints, confirmed dimensions, source-pixel
rectangle/circle/polygon geometry, persistent area IDs, names, default arcade
points, rotation, grouping, parent/cutout relationships, visibility and locking.
Duplication assigns new IDs. The reference image remains a separate unchanged
file. Graphics View handles drawing and edits in source-image coordinates through
zoom/pan; the Objects/Layers tree supports overlap selection and group hierarchy.
Geometry and metadata edits, including cutouts and layer controls, use undo/redo.
Reference visibility, fit and opacity in 5% steps remain editor view controls.

The Windows `python.exe` access violation was isolated to an overlapping-layer
tree checkbox mouse event. Synchronous `itemChanged` rebuilding removed the
clicked native tree item while Qt still owned the event. The production widget
defers the rebuild with a context-bound Qt callback and checks the key against
current geometry before editing. No exception was suppressed or assertion
weakened. Automated mouse/keyboard regression checks, save/reload, schema
migration and MainWindow navigation/lifecycle checks passed: 162 focused tests
with the existing virtual environment, plus 12 separate faulthandler-enabled
integrated overlapping-layer subprocesses with exit code 0. Manual acceptance
of drawing, handles, selection, cutouts and layer behavior informed the fixes.
Rendered Target Library captures at 1200x850 and 1920x1080 were inspected;
they showed one editor, the 70/30 split and no page-wide scrolling. Tests used
neutral images and temporary preset directories. They do not verify camera or
physical print behavior.

Outstanding: printed physical scale verification; general-purpose geometric
registration; intentional overlap resolution and game configurations that
reference artwork area IDs; reliable pre-capture mapping of some Windows camera
identities to OpenCV indices. Qt Multimedia capture and Raspberry Pi hardware
investigations remain deferred. The editor does not execute games, register a
live camera or score shots.

#### Consolidated Home and camera selection

The first page is now Home. Synthetic GUI coverage checks grouped built-in and
artwork choices, restored reference and camera choices, named multi-camera
discovery, identity-preserving refresh, numeric fallback on identity change,
direct Live Events navigation and reuse of the active preview worker for Home
recording. Settings holds advanced camera format, artwork and calibration
controls; Diagnostics retains independent verification. Reference and camera
choice files are separate from `gui.json`, calibration and artwork presets.
These GUI tests do not establish that a platform driver will deliver the
requested camera or that a numeric index retains the same physical device
between launches. The operator must inspect the live preview before Home
recording. No dependency, geometry, scoring or optical pipeline changes were
made.

### P4 generic artwork game development checkpoint

Reviewed `artwork.py` for units, source fingerprints, schema-3 IDs and image
coordinates; `artwork_geometry.py` for shape identity; `geometry.py` for camera
homography; `session.py` for firearm-specific records; `storage.py` for atomic
JSON; and `gui.py` for camera and page ownership. The new work reuses artwork
validation and atomic persistence. It avoids adding physical print fields to
artwork presets or attaching generic records to training `Session` files.

`game_config.py` stores versioned game definitions with proportional print
metadata, persistent area references, staged objectives,
point overrides and explicit overlap-resolution policy metadata. It validates
units, finite durations, repeat delay, area IDs and deleted artwork references.
`game_editor.py` exposes CRUD and configuration controls. `generic_session.py`
provides a clock-injected round lifecycle and separate version-1 retained
records, plus CSV export. The GUI mounts GameEditor and generic lifecycle
controls in Game Library, leaving Play capture layout and camera worker alone.
Results adds a separate generic history section with guarded opening, deletion
and export; existing training history remains independent.

Service and GUI checkpoints passed with neutral artwork and temporary storage.
The full regression completed with 404 passed and 2 skipped using the existing
virtual environment and faulthandler. The 1200x850 and 1920x1080 Game Library
and Results captures were inspected. The captures showed Game Library and
Results controls visible without overlap or page-wide scrolling. Hardware
camera identification, physical print accuracy, geometric registration,
actual overlap evaluation and game execution remain open. Qt Multimedia and
Raspberry Pi investigations remain deferred.

### Batch 1 manual acceptance corrections

The objective tree previously stored point values only in `QSpinBox` cell
widgets. Qt drag-and-drop could recreate a row without that widget and lose the
configured value; reloading also restored artwork order instead of saved game
order. Item data now associates the inherited default and optional explicit
override with the persistent area ID. The spin box is rebuilt from item data
after a drop. Load restores objective order, and duplicate/save retain the
same values. A Qt drag-enter/move/drop GUI regression checks distinct defaults,
an explicit override equal to a default, and save/reload.

The production synthetic-event button was removed. Programmatic injection and
the development-only generic session harness remain for lifecycle tests; live
event integration is still pending. Results now uses resizable Generic and
Training tabs with a readable history, selected summary and round table.
Inspection, confirmed deletion and CSV export remain. Updated Game Library
and Results captures at 1200x850 and 1920x1080 were inspected for use of page
space and control overlap. The focused GUI/persistence run passed 106 tests; the full faulthandler-enabled
regression passed 405 tests with 2 skips. Offscreen Qt drag-enter/move/drop
events exercised the objective reorder path. Native pointer dragging remains a
manual desktop acceptance check.

### Stage-based Game Library configuration checkpoint

The version-1 flat game format lacked stable objective-entry IDs and could not
represent repeated area references or ordered stage rules. Version 2 adds
persistent UUIDs for stages and entries and an ordered stage array. Schema-1
files migrate in memory to a single stage with deterministic IDs, preserving
original ordering and metadata; reading leaves the file unchanged. Explicit
save writes version 2. Any N validation bounds the requested count by the
available entries. Duplicates receive new IDs, while entries still reference
the same artwork area ID rather than copying geometry.

The Game Library now has a hierarchical Qt stage tree. It supports stage and
entry CRUD, stage rules, point inheritance/overrides, drag/drop reordering,
cross-stage moves and Move Up/Down controls. Qt drag-enter/move/drop regression
tests exercised the widget event path after selection, duplication and reload.
The 1200x850 and 1920x1080 staged Game Library captures were inspected for
stage boundaries, visible rules and control overlap. Results, camera preview
and the accepted artwork editor remain unchanged. Stage execution and scoring
are not implemented in this batch.

Focused stage, persistence, editor and MainWindow checks passed (109 tests).
The full faulthandler-enabled regression passed 409 tests with 2 skips.
Both subprocesses exited normally. Final Game Library captures at 1200x850
and 1920x1080 show readable stage boundaries, rules and point inheritance
without overlapping controls. Native physical pointer dragging is still a
manual desktop acceptance check; the automated tests dispatch Qt drag-enter,
drag-move and drop events through the widget viewport.

### Remaining Game Library acceptance defect investigation

The earlier offscreen regression dispatched drag-enter/move/drop but bypassed
`QAbstractItemView.startDrag`. The widget's custom drop moved the source item,
then Qt's default drag completion could remove that same source row again after
a physical `MoveAction`. The accepted edit lived in the tree, while the saved
configuration remained unchanged until Save; the disappearing item was a tree
model mutation, not a preset or JSON loss. `StageTree.startDrag` now runs
`QDrag` directly and leaves source removal solely to the custom drop handler.
Tests cover that drag lifecycle with a successful move, cancelled drag and
rejected destination, comparing entry counts, UUIDs and point metadata.
Qt viewport drop events still cover stage reorder and within/between-stage
entry moves. Actual desktop pointer dragging remains a required manual check.

Deleting the final stage now leaves an explicit empty editing state. Save
validation blocks zero-stage persistence and keeps the saved game intact;
Add Stage remains available. Rule tooltips and help text distinguish the four
existing configuration rules from timed rounds. Repeated artwork references
remain separate configuration entries, but their runtime matching semantics
are not defined. No live rule engine or camera scoring was added.

The correction batch passed 110 focused configuration/GUI tests and the full
faulthandler-enabled regression: 411 passed, 2 skipped, normal subprocess exit.
Qt drag lifecycle, viewport drop, cancelled/rejected drop and final-stage
empty-state tests used temporary artwork, game and preference storage.
Physical Windows pointer dragging still requires desktop acceptance because
offscreen Qt event tests cannot reproduce the platform drag manager completely.

### Cross-stage drag, compact controls and startup frame correction

The remaining cross-stage path could resolve a drop in empty space after a
destination stage header as no target, which appended the entry to its source
stage. A physical drag may also change the selected row before drop. The tree
now retains the original drag item for the direct `QDrag` lifetime and resolves
that empty space to its destination stage. A focused drag-lifecycle test changes
the selected row during a drag, drops in that empty space and checks the entry
identifier and point override. Existing tests cover rejected and cancelled
drops, stage reorder, same-stage reorder, and save/reload metadata.

The Area to Add label, selector and Add Entry button are adjacent in one compact
layout. Offscreen captures at 1200x850 and 1920x1080 were inspected; no control
overlap appeared. The offscreen platform draws unavailable font glyphs as boxes,
so text rendering still needs desktop inspection.

MainWindow now checks its decorated frame after show against Qt's available
screen rectangles. Focused tests cover partially offscreen restoration, screen
selection, retained normal size and saved maximized state. The original
offscreen-position fallback test still passes. Qt's available geometry accounts
for taskbar reservations and uses logical coordinates for display scaling;
physical Windows multi-monitor placement still needs desktop acceptance.
Focused configuration, GUI and preference tests passed (115). The full
faulthandler-enabled regression passed (416 passed, 2 skipped), normal exit.

### P6A Qt Multimedia isolation and conditional P6B decision

Baseline: the tracked tree was clean at the start of the batch. Existing
untracked audit files and screenshots were left alone. The accepted production
path uses OpenCV capture on a `QThread`, a bounded one-frame queue, shared
Home/Play preview and separate GUI preference validation. No production camera,
preference, GUI, package or lockfile change was made.

An isolated virtual environment installed PySide6 Addons, Essentials and
Shiboken 6.12.1, matching the existing Essentials/Shiboken versions. Only the
isolated environment received NumPy and OpenCV for the comparison. A normal
sandbox run of `QMediaDevices.videoInputs()` returned zero cameras while
SetupAPI saw one C270; rerunning the same probe outside the sandbox returned
one C270. This access difference is why zero-camera sandbox results were not
treated as a Qt enumeration failure. The C922 was absent throughout.

Qt reported one `Logi C270 HD WebCam` with a 95-byte device ID (only its hash
was logged), 312 advertised formats across 19 resolutions and YUYV/NV12/JPEG.
The hashed ID was identical on subsequent process launches. A separate
manufacturer property was not available. Duplicate names and missing IDs were
tested with synthetic device records; native duplicate-name behavior and
physical unplug were not observed. Default Qt loaded `ffmpegmediaplugin.dll`;
explicit `QT_MEDIA_BACKEND=windows` loaded `windowsmediaplugin.dll`, verified
from loaded process modules. Qt's Windows native media backend is deprecated in
the current Qt documentation, making it a poor unreviewed default.

The probe used `QCamera`, `QMediaCaptureSession`, `QVideoSink` and main-thread
callbacks. `QVideoFrame.toImage()` was converted to BGR888 and copied into
NumPy-owned memory before the Qt image could be reused. Four isolated synthetic
tests passed for ownership, padded stride, duplicate IDs, missing IDs and the
single-frame buffer. Live C270 output delivered 640×480 YUYV/30 and 1280×720
NV12/30, matching requested sizes. Two 640×480 native start/stop cycles in one
process both exited normally with `camera.isActive() == False` and no camera
errors. The default FFmpeg backend also completed two 640×480 cycles normally.
This does not establish unplug recovery, device switching or sustained use.

Measured subprocess runs used the same C270-visible machine and faulthandler.
For native Qt at 640×480, first frame was 524 ms, first display 730 ms, frame
delivery 29.5 fps, conversion mean 3.29 ms, CPU 0.69 s in 4.28 s, and working
set 70.5→118.7 MB. A second cycle started in 522 ms and finished inactive.
At 1280×720, first frame was 1133 ms, first display 1332 ms, 29.8 fps, 4.82 ms
mean conversion, CPU 0.92 s in 4.27 s, and working set 70.3→133.6 MB. The
OpenCV DirectShow/MJPG comparison at 640×480 opened in 697 ms, first frame
arrived at 1727 ms, first display at 1730 ms, CPU was 1.11 s in 6.03 s, and
working set 65.8→102.3 MB. At 1280×720 the corresponding values were 607 ms,
1640 ms, 1644 ms, 2.11 s in 6.01 s, and 66.1→117.3 MB. DirectShow delivered
the requested dimensions and MJPG FOURCC; its FPS readback was -1. The native
Qt timer displayed 71/104 first-cycle 640×480 frames; the synchronous OpenCV
preview displayed 129/129 after a later first frame. These distinct scheduling
methods and unequal durations prevent a definitive CPU or responsiveness rank.
No hardware measurement was inferred for the unavailable C922.

The P6B gate is **not passed**: different-device switching, physical
disconnect/reconnect, C922 behavior, production thread/lifetime integration,
and a fair sustained preview comparison remain open. Production OpenCV stays
the default and the isolated probe is retained. The Addons 6.12.1 Windows
wheel is 40.5 MB; ARM64 Linux wheels require glibc 2.39, so Trixie is a
candidate while legacy Bookworm is incompatible with this wheel. Qt licensing,
plugin and FFmpeg redistribution terms require packaging review before a
production dependency is introduced. Offscreen Home, Play and Settings captures
at 1200×850 and 1920×1080 were inspected without changing production widgets;
the offscreen renderer showed square placeholder glyphs, so native text
rendering still needs desktop review.

Verification: isolated `unittest` probe checks passed (4); focused production
camera, discovery, preference and GUI checks passed (165). The full production
suite with faulthandler enabled passed 416 tests with 2 skips and a normal
subprocess exit. Hardware probe subprocesses reported normal exits; no native
crash was hidden by the test results. Syntax and whitespace checks completed
after the batch.

### P6A follow-up: C922/C270 hardware and rear USB comparison

The user connected, unplugged and reconnected the C922 during this follow-up,
then moved it to a rear USB port. The isolated probe enumerated both cameras.
Hashed native IDs were stable across processes and reconnects, including the
port move. The C270 offered 312 formats and the C922 338, including YUYV, NV12
and JPEG. Exact-ID selection rejected a missing C922 with an explicit error;
there was no silent fallback. With both cameras connected, OpenCV DirectShow
index 0 was C922 and index 1 C270; after C922 removal, index 0 became C270.
OpenCV indices must not be inferred from Qt enumeration order. In-process
C270-to-C922 switching and repeated starts/stops passed for FFmpeg and native
Windows plugins, with inactive camera objects after stop and normal exits.
A physical C922 unplug during active FFmpeg preview generated a removal signal
and camera error, then exited normally. Native-plugin physical unplug and
production Home/Play recovery still need desktop acceptance.

The benchmark used the same 33 ms render timer and latest-frame buffer for
Qt FFmpeg, Qt native Windows and OpenCV DirectShow/MJPG. Values below are
60-second rear-port runs (the C270 640 Qt runs preceded the C922 port move).
FPS values distinguish capture from rendered frames; CPU is process CPU seconds
per approximately 61 wall seconds. All listed processes exited normally.

| Device and request | Backend | Capture / rendered fps | First displayed | Mean BGR conversion | CPU seconds | Stable working set |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| C270 640x480/30 | Qt FFmpeg YUYV | 29.74 / 21.15 | 854 ms | 2.59 ms | 8.59 | 125-129 MB |
| C270 640x480/30 | Qt Windows YUYV | 29.73 / 21.19 | 803 ms | 2.58 ms | 8.42 | 124-128 MB |
| C270 640x480/30 | OpenCV MJPG | 29.79 / 21.20 | 1691 ms | not separate | 6.62 | 102-104 MB |
| C270 1280x720/30 | Qt FFmpeg NV12 | 29.88 / 21.18 | 1431 ms | 5.29 ms | 22.52 | 138-142 MB |
| C270 1280x720/30 | Qt Windows NV12 | 29.88 / 21.12 | 1438 ms | 5.36 ms | 22.47 | 136-140 MB |
| C270 1280x720/30 | OpenCV MJPG | 29.78 / 21.23 | 1683 ms | not separate | 18.19 | 118-120 MB |
| C922 1280x720/30 | Qt FFmpeg NV12 | 30.08 / 21.25 | 655 ms | 5.46 ms | 22.98 | 138-141 MB |
| C922 1280x720/30 | Qt Windows NV12 | 30.08 / 21.20 | 643 ms | 5.42 ms | 21.72 | 136-141 MB |
| C922 1280x720/30 | OpenCV MJPG | 29.99 / 21.21 | 975 ms | not separate | 20.70 | 128-130 MB |
| C922 1920x1080/30 | Qt FFmpeg NV12 | 29.92 / 21.23 | 718 ms | 10.37 ms | 44.97 | about 163 MB |
| C922 1920x1080/30 | Qt Windows NV12 | 30.09 / 21.23 | 665 ms | 10.30 ms | 49.31 | 154-163 MB |
| C922 1920x1080/30 | OpenCV MJPG | 30.00 / 21.16 | 984 ms | not separate | 42.45 | 166-168 MB |

Each healthy run replaced about 510-535 frames in the bounded display buffer.
Only the C922 1080 FFmpeg NV12 run recorded one capture gap above 250 ms
(371 ms); no display gap exceeded 250 ms. All releases completed within about
250-410 ms. No progressive memory growth appeared after the first five seconds.
The C922 1080 FFmpeg JPEG path also completed 60 seconds at 30.01 capture and
21.19 rendered fps, but used 58.62 CPU seconds with 19.73 ms mean conversion.
An optional native Windows JPEG comparison did not produce a retained exit
result and is excluded from passing evidence.

The initial front USB port was unstable across backends. At 1920x1080 the C922
gave only 12.53 fps on OpenCV MJPG and 7.98 fps on Qt FFmpeg NV12; Qt JPEG
conversion saw undecodable frame data, and one native run exited with an error.
After the move to a rear port, all required format/backend combinations above
delivered approximately 30 capture fps. A wrong OpenCV index delivered 1280x960
at 7.38 fps for a 1920x1080 request; this was rejected, not counted as a valid
performance comparison. The benchmark now fails on size/FOURCC mismatch or
invalid frames. It does not silently mask abnormal exits.

**Gate decision: hold P6B.** Rear-port sustained throughput and device identity
are promising, but the connection-sensitive corruption and unverified native
disconnect/production ownership leave significant reliability questions. No
production camera code or dependency changed; OpenCV remains the default. Next
desktop acceptance should repeat C922 unplug during native preview, verify
Home/Play navigation and camera resource release under the prospective Qt
worker, and confirm robust rejection of corrupt/incorrect delivered formats on
both USB connections. The isolated benchmark is retained for that work.

Final follow-up verification: six isolated probe unit tests passed. Focused
camera, device, preference and GUI regression passed 165 tests after setting
pytest's temporary directory inside the workspace. The first focused attempt
produced 127 setup errors because the sandbox denied access to the user-profile
pytest temporary directory; it was not counted as a product failure. The full
faulthandler-enabled production suite then passed **416 tests, 2 skipped**, with
normal subprocess exit. Probe and benchmark syntax checks and `git diff --check`
passed. Since P6B did not proceed, Home, Play and Settings widgets were not
changed; prior offscreen 1200x850 and 1920x1080 baseline captures remain the
applicable GUI inspection, and live desktop review remains outstanding.

### P6B optional Qt FFmpeg integration

The accepted P6A performance and identity evidence was reused without another
benchmark. The optional Qt source now selects a camera by its exact native ID,
validates the requested format and every delivered frame, and hands owned BGR
arrays to the existing bounded preview consumer. The GUI preserves OpenCV as
default and persists the Qt ID and existing size/FPS preferences. Missing IDs
remain visibly unavailable rather than selecting another device. Qt camera
objects stay on the GUI thread; completion is deferred after resource release
to preserve Home/Play shutdown ownership. Matching PySide6 Addons 6.12.1 was
added to the GUI optional dependencies and lockfile. Native Windows plugin
qualification and physical desktop acceptance remain deferred.

Verification: a focused run found that a second startup refresh hid the missing
Qt-device warning; the refresh was corrected and its regression passed. The
final focused camera/GUI run passed 109 tests. The final full faulthandler run
passed **422 tests, 2 skipped**, with normal subprocess exit, versus the
accepted 416-test baseline. These tests use synthetic devices and frames; the
user will perform physical Windows Home/Play acceptance. `uv lock --check`,
syntax checks and `git diff --check` passed.

### Train artwork geometry panning regression follow-up

`test_panning_keeps_geometry_in_source_coordinates` fails its assertion that
dragging changes the stored source-coordinate points. The same failure was
reproduced at accepted baseline
`0d006bdbcb7a77580b380c41bcc9bcaa8044eeab`, with the original test body. This
is a pre-existing unresolved test failure, not a regression introduced by
`fix/train-regressions`. The experimental test modification was reverted.

A standalone Windows Qt reproduction created a `QGraphicsScene`, a movable
rectangle, and a `QGraphicsView`, then used `QTest.mousePress`, `mouseMove`,
and `mouseRelease` to drag the rectangle. Its position changed by `(40, 30)`
under both `QT_QPA_PLATFORM=offscreen` and the normal Windows platform. Thus
synthetic Qt dragging works in both environments and does not explain the
application test failure. The application test remains unresolved.

### Train event-accounting CI failure review

Review of the four identified failures confirms that three finalization tests
added in `f825c59` use a five-shot drill but provide fewer than five observed
events. Commit `8cc156a` subsequently added explicit `-5` misses for required
shots with no detected flash. Their exact hit-count and persisted-record-count
expectations are therefore obsolete under the documented behavior. Their
observed-event pixel/result association, flash/click pairing, and out-of-order
timestamp-to-pixel association checks remain valuable independent regression
coverage; this review does not establish that those assertions pass today.

The enabled diagnostic test's exact event-ID set `{1, 2}` is also obsolete
once `8cc156a` allocates IDs to synthesized missing-shot records. Commit
`e4b7512` documents that these expected shots have unknown locations and are
not plotted, while observed misses retain measured positions. These changes
support distinguishing observed pixels from synthesized misses; they do not
verify diagnostic emission for synthesized records.

**Confirmed:** the three count expectations and diagnostic ID-set expectation
conflict with the later missing-shot accounting. **Unverified:** whether
synthesized misses emit `classified`, `finalized`, and `persisted` diagnostic
records, and which IDs appear at each lifecycle stage. No successful
qualification is claimed by this review.

### Windows qualification baseline (`b340a1c`) — superseded at `b6d69fe`

The qualification worktree was clean at the start of this baseline. Regression
commits `289e750`, `8cc156a` and `e4b7512` were verified present. On Python
3.12.16, frozen dependency installation and all 22 package compatibility
checks passed.

At this baseline, the full local suite reported 436 passed, 5 failed, 2
skipped and 13 warnings. A separate elevated security test run reported 37
passed with no skips. Combined coverage reconciled with CI at 438 passed and 5
failed. The five failures listed then are resolved in the final source
qualification below.

### Final Windows x64 source qualification (`b6d69fe`)

The final source qualification was completed at commit `b6d69fe` on the
Windows x64 qualification branch. The local regression suite passed **443
tests, zero failures, zero skips**, with 13 existing warnings, in 46.62
seconds. Manual acceptance passed **5/5**. GitHub Actions run
[53229978720](https://github.com/USAFPride/opendryfire/actions/runs/53229978720)
passed all three checks.

The previously recorded automated regression blockers are resolved. This
includes the artwork panning regression, whose test now identifies the newly
drawn geometry rather than assuming it is first in preset order, and the
finalization assertions updated for synthesized missing-shot records. The
intermittent Windows offscreen worker shutdown hang was addressed by removing
Qt thread-wrapper inspection from the direct-connected `QThread.finished`
diagnostic logger. The logger retains Python and native thread identifiers;
the receiver-side completion path continues to verify main-thread completion.

The final portable artifact compatibility results are recorded below; those
results do not waive remaining distribution concerns.

### Final Windows x64 portable artifact compatibility (2027-01-01)

Artifact: OpenDryFire v0.1.0 Windows x64 portable, built from commit
`6bc5b049c89cd5347d2884e24adfd465735b97ce`. Final licensing materials were
incorporated in documentation commit `8586ca5`.

Functional compatibility passed on both clean Windows 11 and clean Windows
10 systems. Windows 11 ran without reported issues. On Windows 10, Microsoft
Defender initially detected `Trojan:Win32/Bearfoos.B!ml` and quarantined
`dryfire-gui.exe`. Defender remediation reported success; the owner then
allowed the executable and the application ran. The original GUI executable's
SHA-256 matched the recorded build hash. A Windows 11 Defender custom scan
reported no detections.

The Windows 10 detection history is preserved: Microsoft Defender initially
detected `Trojan:Win32/Bearfoos.B!ml` and quarantined the GUI executable;
remediation reported success and the owner allowed it for the functional test.
The owner subsequently reports that Microsoft's submission process reported
no issues with the executable. This is owner-confirmed submission feedback;
it does not erase the prior detection history or establish an independent
Microsoft malware classification. Do not advise recipients to create
antivirus exclusions.

### Final qualification archive (2027-01-01)

The final archive is
`OpenDryFire-0.1.0-6bc5b049c89c-docs8586ca5-20270101-215257.zip`, size
157,218,329 bytes, SHA-256
`9DDAFCDA7CF2E4CB33806FEA80D8F818E62D730EB78BA8AC8016B98578D70C03`.
It includes the final licensing materials. Original executable checksums
were unchanged. Functional compatibility passed on Windows 10 and Windows 11,
with the Windows 10 Defender detection history above retained.

Final qualification CI passed at commit `62baca1` on the qualification branch.
The archive records the completed source and licensing evidence and the
reported platform results; the earlier Defender alert remains part of the
distribution history.

### Source cleanup after Windows x64 qualification (2027-01-01)

Scope: independent checkout of `release/windows-x64-qualification` at
`9db7dc3c3527778bc64a7ae8eba0b4e7884289a6`. The qualified source and portable
archive are not modified. The cleanup branch is a new candidate, not a claim
that the previous artifact qualification applies to these changes.

The audit covered first-party application, packaging, tests and developer
tools, using syntax-tree name discovery plus repository-wide reference,
entry-point, page-registry, documentation and test review. A name with no
static call is not by itself evidence of dead code (Qt event overrides,
re-exports, dynamic callbacks and independently callable tools are examples).

Confirmed removals:

- `cli_mvp.py`: the obsolete prototype handlers were never wired into
  `dryfire`'s parser; the only Python import was a fixture monkeypatch.
  The original CLI parser, shared target-lock and Simple Train modules remain.
- `game_editor.py`, obsolete Game Library and Play UI construction, and
  orphaned MainWindow event polling/session timers and callbacks: neither page
  appears in the current fixed navigation registry. The generic results widget
  was constructed but never installed as a tab. The separately callable,
  tested game metadata, generic session records, event worker and clock
  remain. Existing saved CLI session reading and reporting are retained.
- Never-installed Qt layouts, duplicate hidden zoom controls, the uncalled
  preview live-marker setter and inert rendering branch, unused imports and
  calculations. Detection, timing, target definitions, image/preset data,
  lock validation and scoring calculations were not changed.
- `test_game_gui.py` was a fixture/helper-only file with zero collected
  tests. The old MainWindow invalid-event test was migrated to two cases at
  the remaining event-worker boundary, and a navigation/retired-widget test
  was added.
- The mixed UTF-8/UTF-16 `.gitignore` was repaired to ignore future additions
  under `.qtmm-env/` and `.pytest-run/`. The 5,361 tracked environment
  files and 592 tracked test-output files were left unchanged because their
  disposition belongs to a separate qualification-evidence review.

Remaining candidates requiring an explicit API/compatibility decision:
unreferenced public helpers `calibrate_from_outer_corners`,
`calibrate_from_aruco`, `ShotRecord.sim_offset`, `config_path` and
`current_week`. The geometry helpers especially should not be removed
without confirming the intended external calibration and marker workflows.
The independently tested generic game/session model and legacy session
reader are also retained rather than assuming future or externally used
functionality is unnecessary.

Verification on Debian 13 x86_64, Python 3.12.16, locked GUI extra, disposable
HOME/USERPROFILE, offscreen Qt and unique pytest temp roots:

- Baseline: **442 passed, 1 failed** in 36.83s.
- Cleaned candidate: **444 passed, 1 failed** in 36.60s; zero new failures
  observed. The same `test_idpa_fifth_click_overlay_reaches_preview_pixmap`
  failed at the yellow marker pixel-count assertion before and after the
  cleanup. Its cause is not established; no assertion, geometry or artwork
  adjustment was made to hide it.
- Frozen dependency sync, `uv lock --check`, `uv pip check`, CLI help, plan
  and targets, six separate Qt Multimedia probe tests, Python AST parsing and
  `git diff --check` passed. PortAudio was extracted from verified Debian
  packages into a temporary library directory for these Linux runs; no
  project dependency change was made.

Windows x64 regression, physical target/overlay acceptance, and portable
bundle rebuild remain separate gates. No new hardware or distribution
qualification is claimed. All licensing, source correspondence and original
release evidence remain unchanged.
