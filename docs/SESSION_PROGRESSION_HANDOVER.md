# Source and Windows release-readiness handover

## Source checkpoint

- Remediation branch: `fix/windows-dependency-licensing-ci`
- Exact source base: `e28f6507dd3c21c6afbc4e02710be52fb21d88e5`
- This branch preserves the session-progression source corrections and does not
  alter detection, scoring, calibration, geometry, or session behavior.
- Windows regression validation: 433 passed, 2 symlink-capability skips, 13
  warnings. Focused Target Library integration: 15 passed. See the design note
  for lock, Python audit, CLI, and profile-hash results.

## Preserved software corrections

- Session finalization replays retained misses and classified flashes in chronological order through one progression state.
- Result rows, markers and persisted event fields remain associated with their event.
- A new session clears prior displayed rows and marker lists when Start is pressed, before the delay; saved history remains intact.
- Opt-in event lifecycle diagnostics correlate classified, finalized and persisted events by session event ID. They are disabled by default with `OPENDRYFIRE_EVENT_DIAGNOSTICS` unset.
- Overlay revision compatibility correction is present in the source ancestry; it uses shared target geometry and saved lock transformation.

## Acceptance evidence

Evidence package: `C:\projects\opendryfire\OpenDryFire-Acceptance-Evidence`.
The recovered runtime log, its separately matched disposable profile copy,
earlier distinct profile records, and verified SHA-256 manifests are under
`collected-original-runtime`. The README documents both profile origins and
the 12-session/32-event log-to-JSONL consistency result. Five undocumented
sessions count only as software record-integrity evidence, not physical
acceptance.

## Outstanding issues

- Operator-reported visible events missing from final session records. Logged and persisted events reconcile; event completeness is not established.
- Operator-reported initial classification discrepancy. The operator expected a different score for one event; correct physical classification is not independently established.
- Operator-reported oversized overlay following re-lock. Source shares geometry and lock transformation between rendering and classification; the physical scale cause remains unresolved.
- Earlier intermittent overlay visibility symptom remains unresolved.
- Test-isolation incident: a disposable test home contained a Malwarebytes log. Whether that log was removed during earlier cleanup could not be confirmed.

These are separate from the verified synthetic software corrections. Physical
acceptance is incomplete; the evidence package is not release approval.

## Windows dependency and packaging handoff

- The OpenCV lock selects `5.1.0.95` on non-Darwin platforms and retains
  `5.0.0.93` on Darwin to preserve macOS 13/14 wheel availability. The Windows
  wheel contains FFmpeg 9.0.2, replacing the vulnerable FFmpeg 8.1.1 in the
  prior Windows wheel. The Darwin FFmpeg advisory exposure remains unresolved.
- PySide6 Essentials/Addons and shiboken remain at 6.12.1. Qt's fixed 6.12.2
  release was not available at this review date. Treat GUI distribution as
  blocked until a verified fixed PySide wheel is available and rescanned.
- The installed Python environment passed `pip-audit 2.9.0` with no known
  Python-package vulnerabilities. This does not scan embedded Qt, FFmpeg,
  OpenCV, numerical, or other native binaries; see
  [`THIRD_PARTY_REDISTRIBUTION.md`](THIRD_PARTY_REDISTRIBUTION.md).
- Packaging checkpoint `66281d8f4c5d3617cef8012a318a5ea36777a216` shares base
  `34bbdc5` with this source but does not contain the source changes through
  `e28f6507`. Carry forward only its packaging recipes, group, wrappers and
  build tooling. Re-resolve from this source, build a fresh Windows x64
  one-directory bundle from a clean tree, produce a new native inventory, and
  repeat smoke, license and security checks. Do not reuse its binaries or
  baseline-specific hashes.
- The bundle spec needs an explicit artifact-level license-notice review.
  Include applicable OpenDryFire, Qt/PySide, OpenCV/FFmpeg, NumPy/SciPy and
  other collected-component notices, and document the Qt licensing path,
  relinking/source availability, and applicable installation information.
- Raspberry Pi and Linux ARM64 qualification are deferred and have been
  removed from this checkpoint's CI qualification. No compatibility claim is
  made for those platforms.

## Verification and remaining release blockers

The regenerated lock passed `uv lock --check`; frozen GUI sync and
`uv pip check` passed. The focused Target Library integration file passed
15/15. The full isolated suite passed 433 tests with the 2 existing
symlink-capability skips and 13 existing deprecation warnings. CLI `--help`,
`plan`, and `targets` checks passed. Thirteen files in the original
`C:\Users\usafp\.dryfire` profile had identical SHA-256 hashes before and
after.

The pip-audit requirements-install mode failed on this Windows host while
trying to build CFFI from source because MSVC is unavailable. The installed
environment mode succeeded with no known Python-package vulnerabilities.
The owner has temporarily accepted the two Qt 6.12.1 font CVEs under the
exposure assumptions and user mitigations in
[`RELEASE_SECURITY_NOTICE.md`](RELEASE_SECURITY_NOTICE.md); update PySide as
soon as a verified compatible fixed release is available. Native vulnerability
review remains separate. Source-level notice and LGPL review are documented in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md), but the release owner still
must choose and satisfy the Qt licensing path and reconcile exact bundled
licenses. The final PyInstaller bundle has not been built or inspected.
Physical acceptance limitations above also remain unresolved. No distribution
binaries were produced.
