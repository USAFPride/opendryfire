# OpenDryFire source handover index

## Source and commit history

- Repository: `C:\projects\opendryfire`
- Windows release worktree: `C:\projects\opendryfire\.worktrees\windows-x64-rc`
- Branch: `release/windows-x64-rc`
- Current source checkpoint: `23156c89cd179e9daf97aa61782c48991e73271c`
- This handover consolidates the validated source at `4e4e5d69232b809adf7153fcf0ca56f540181b89`, Windows packaging preparation at `3dae52ecf746100a743419563ee66ef6408442fb`, and the Qt licensing/security documentation follow-up at the current checkpoint.
- Packaging patterns originated at `66281d8f4c5d3617cef8012a318a5ea36777a216`; only packaging files were ported. Current application source was retained.

## Verified software and regression status

At the release-preparation checkpoint, frozen lock checks, GUI and packaging dependency sync, `uv pip check`, and the local Python dependency audit passed. The full isolated Windows suite reported **433 passed, 2 symlink-capability skips, 13 dependency warnings, 0 failed**. The original profile inventory contained 13 files and all SHA-256 hashes were unchanged. See `docs/DESIGN.md` for the verification record and `docs/TEST_SUITE_AUDIT.md` for test-suite context. No test is a substitute for physical accuracy acceptance.

Important locked versions include OpenCV 5.1.0.95 on non-Darwin platforms, PySide6 Essentials/Addons and shiboken6 6.12.1, NumPy 2.5.2, SciPy 1.18.0, and sounddevice 0.5.6. Darwin retains the older OpenCV wheel range for macOS 13/14. Raspberry Pi and Linux ARM64 qualification is deferred; no compatibility claim is made for them.

## Accepted Qt risks and planned update

The project owner temporarily accepts CVE-2026-124632 (Qt-rated Low, CVSS 0.2) and CVE-2026-124650 (Qt-rated Medium, CVSS 4.0) in Qt 6.12.1 under the exposure assumptions and mitigations in `docs/RELEASE_SECURITY_NOTICE.md`. Source inspection found no app font-import or explicit font-loading API; ordinary UI text still uses platform fonts, so exposure is reduced but not zero. Update aligned PySide/Qt Python packages to a verified compatible fixed release and rerun security and regression checks when available. The accepted risks do not waive other findings or license obligations.

## Licensing and redistribution

OpenDryFire remains Apache-2.0 with the repository `LICENSE` and `NOTICE`. LGPLv3 is the preferred Qt route; the package license choices and source-level notices are indexed in `docs/THIRD_PARTY_NOTICES.md`, with the component inventory in `docs/THIRD_PARTY_REDISTRIBUTION.md`.

Before distribution, inspect the actual native inventory, verify all selected modules and plugins’ licenses, include required full license/copyright notices, provide corresponding source under distributor control, and verify library replacement/relinking and applicable installation-information obligations against the artifact and distribution method. These artifact-specific LGPL checks are not yet established.

## Packaging preparation

The Windows x64 PyInstaller onedir wrappers, spec, build tooling, and packaging group are in `packaging/`. The spec includes application resources plus the project and user-facing security/license notice files. No release binary was built or reused. Build only after the remaining artifact-specific license review, then run the documented clean-profile smoke checks and generate fresh native-binary and SHA-256 inventories. Do not treat packaging preparation as a release or publication.

## Physical acceptance limitations

Physical acceptance remains incomplete. Operator-reported issues include occasional missing laser detections, inconsistent physical classification, and an oversized overlay after re-locking. The overlay size symptom has not been reproduced. Synthetic event-lifecycle and overlay-revision tests verify software contracts, not physical detection or classification accuracy. The evidence index and operator observations are recorded in `docs/DESIGN.md` and `C:\projects\opendryfire\OpenDryFire-Acceptance-Evidence\README.md`.
