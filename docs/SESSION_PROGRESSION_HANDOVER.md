# OpenDryFire source handover index

## Source and commit history

- Repository: `C:\projects\opendryfire`
- Windows release worktree: `C:\projects\opendryfire\.worktrees\windows-x64-rc`
- Branch: `release/windows-x64-rc`
- Current application source checkpoint: `4a095fd74891f40e771aabdbd7ddc08659c65d34`
- Current release worktree HEAD after packaging source-isolation validation: `29a708e06f22fd0878cb89d33c0b2861c2a70b4a` (packaging and test files only; no application source changed).
- Earlier source, packaging, and licensing history remains described by the referenced commits in this handover and the linked release documents.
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

## CLI inventory and release verification

Reviewed against the consolidated application source checkpoint
`4a095fd74891f40e771aabdbd7ddc08659c65d34`; the packaging-only source-isolation
commit is `29a708e06f22fd0878cb89d33c0b2861c2a70b4a`. The command registry is
`src/opendryfire/cli.py:1160-1264`. `dryfire --help` was run from the release
worktree and displayed the same 12 registered subcommands listed below.

| Current command | Status and documentation |
| --- | --- |
| `probe` | Supported; documented in README quick start. Lists camera/microphone devices and measured frame rate (`cli.py:1180`, handler at 261). |
| `use-camera` | Supported; documented in README quick start. Stores the selected camera (`cli.py:1184`, handler at 328). |
| `spike` | Supported; documented in README quick start. Measures laser visibility (`cli.py:1188`, handler at 370). |
| `autocal` | Supported; documented in README quick start and design notes. Derives detector thresholds (`cli.py:1197`, handler at 479). It is omitted from the `cli.py` module’s introductory command synopsis. |
| `calibrate` | Supported; documented in README quick start. Captures target calibration (`cli.py:1204`, handler at 537). |
| `run` | Supported; documented in README quick start. Runs a plan block (`cli.py:1211`, handler at 606). Options include `--timer`, `--no-timer`, `--no-audio-gate`, `--no-sound`, and `--dry-run`. |
| `audiocal` | Supported; documented in README quick start. Measures room noise and striker clicks (`cli.py:1231`, handler at 1044). |
| `sounds` | Supported and described by CLI help/module synopsis; absent from the README quick-start commands. It previews feedback chimes (`cli.py:1238`, handler at 1082). |
| `plan` | Supported; documented in the README Plans section. Displays the selected plan (`cli.py:1242`, handler at 1102). |
| `vault` | Supported; documented in the README session-storage section. Configures optional Markdown export (`cli.py:1245`, handler at 1116). It is omitted from the module synopsis. |
| `report` | Supported; documented in README quick start. Summarizes saved sessions (`cli.py:1254`, handler at 977). |
| `targets` | Supported and present in CLI help/module synopsis; README has no direct user command example. Displays geometry and can write marker sheets with `--markers` (`cli.py:1258`, handler at 998). |

The root `--plan PATH` option selects a plan for commands that consume one;
the `plan` subcommand reports the active selection. They are different actions,
not duplicate commands (`cli.py:1160-1166`, 1242). The separate `dryfire-gui`
entry point is registered in `pyproject.toml` and documented in README; it is
not a `dryfire` subcommand.

### Legacy, undocumented, and potentially obsolete items

- No currently registered subcommand is an alias or a clear duplicate of
  another. The paired `run --timer` and `run --no-timer` flags express opposite
  overrides rather than aliases.
- `run --no-audio-gate` is exposed in parser help (`cli.py:1219-1220`) but is
  not documented in README. README states that scoring requires both flash and
  click signals (`README.md:149-151`). This is a user-facing contract mismatch
  requiring owner/design review; this handover does not change the option or
  scoring behavior.
- `sounds` and `targets` are discoverable through CLI help but are lightly
  documented outside the code. Add user-facing descriptions only after
  confirming their intended release workflows.
- `docs/MVP_CLI_WIRING.md` is stale implementation guidance: it instructs
  wiring `drill` and `lock-status`, but neither is registered by current
  `cli.py:1160-1264`. The referenced handlers remain in
  `src/opendryfire/cli_mvp.py:42-72`; current CLI source does not import them.
  At this historical checkpoint no command or module was removed. The later
  source cleanup removed the disconnected prototype; the current CLI parser,
  Train controller, shared lock and drill modules remain.

### Isolation and remaining verification

The source-isolation regression passed **4 tests**. It checks allowed import
roots, rejects an unrelated worktree path and module origin, and verifies that
Python environment variables are scrubbed. Both `opendryfire.cli` and
`opendryfire.gui` were independently imported under isolated Python and
resolved to this worktree’s `src` directory. A simulated
`PYTHONPATH=session-progression-integrity\src` was rejected by the build
preflight. The five packaging/test files were committed in
`29a708e06f22fd0878cb89d33c0b2861c2a70b4a`.

The reviewed 385-file artifact remains unchanged; its saved CLI and GUI
PyInstaller analysis records point to the release worktree source. No new
bundle was built. The full PyInstaller build still requires a clean worktree,
so verify both analyses from the committed source-isolation change before
producing any replacement artifact. `dryfire --help`, `dryfire plan`, and
`dryfire targets` passed; the latter two ran with a newly created disposable
profile and left it empty. Resolve/document the `--no-audio-gate` contract
before release approval. These CLI checks do not replace outstanding license,
security, or physical-acceptance gates.

## Maintenance regression checkpoint

At checkpoint `8ee0e7a962e13317679190256c8c775fffa8d6e6`, the complete
Windows x64 suite ran with offscreen Qt, a disposable profile, a unique
basetemp, and pytest cache disabled: **437 passed, 2 skipped, 13 warnings,
0 failed** in 50.44 seconds. Both skips are host restrictions on symlink
creation in `test_persisted_settings.py` and `test_security_hardening.py`;
the 13 warnings are the existing sounddevice/NumPy shape deprecation warning.
No test-infrastructure, import, or GUI behavior failure was observed, so no
application change was justified by this run. The pre-existing full-suite
result above is superseded by this newer count.

`git diff --check` passed after this record. The reviewed Windows artifact,
compliance evidence, and original user profile were not modified. This is
synthetic software regression evidence, not physical acceptance or release
approval.
