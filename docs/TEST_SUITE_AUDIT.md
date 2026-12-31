# Test suite engineering audit

**Scope and evidence.** This audit reviews the current test tree, pytest configuration, CI workflow, Target Library integration coverage, and repository engineering notes. On 2026-12-31, before skip cleanup, the full suite reported **410 passed, 50 skipped, 13 warnings in 46.88s**. After removing 41 obsolete GUI skips it reported **410 passed, 9 skipped, 13 warnings in 45.51s**. After artwork migrations it reported **417 passed, 3 skipped, 13 warnings in 44.69s**. After simple-drill migration it reported **418 passed, 2 skipped, 13 warnings in 48.34s**. After geometry-contract coverage, the full suite ran with isolated HOME/USERPROFILE, unique basetemp, offscreen Qt and `pytest -rs`: **420 passed, 2 skipped, 13 warnings in 44.72s**. The original-profile before/after SHA-256 inventories matched (13 files). Manual results are operator reported and distinct from automated coverage. Paths and line references below may move as tests change.

## Findings by severity

| Severity | Finding | Recommended remediation | Blocks current release? |
|---|---|---|---|
| High | Large set of skipped tests targets removed GUI pages and stale artwork/simple-drill contracts. | Reconcile skipped node IDs; port still-supported intent, remove obsolete tests with rationale, retain legitimate capability skips. | No, if current workflows are covered; otherwise block affected feature claims. |
| High | Synthetic and mocked coverage does not qualify physical camera/audio or Raspberry Pi behavior; Windows GUI coverage is split. | Make GUI integration collection explicit in CI; execute ARM64 synthetic tests; track Pi and hardware acceptance separately. | No for a software-only release with limits stated; block Pi/hardware support claims. |
| High | Geometry fixture errors can yield plausible but wrong coordinate/size assertions. | Add independently derived backend contract cases for circles, rectangles, polygons and axis-specific offsets. | Yes for geometry changes until affected contracts are covered. |
| Medium | GUI tests often set widget values or call methods directly, bypassing normal user paths. | Add a small number of real-widget workflows while retaining precise calculation tests. | No, unless an affected workflow lacks any end-to-end evidence. |
| Medium | Mocking and overlapping historical tests can hide interface mismatches or duplicate maintenance. | Review mock boundaries and consolidate only after preserving unique recovery/persistence behavior. | No. |
| Medium | Test isolation varies; many worktree-local pytest artifacts exist. | Audit default-path writes, isolate subprocesses and use disposable profiles/temp roots. | Yes if a test can touch user data; otherwise no. |
| Medium | GUI/event timing and 13 dependency deprecation warnings affect repeatability/diagnostics. | Prefer bounded event synchronization; track dependency warning; collect repeat-run flake and duration evidence. | No current failure demonstrated. |
| Medium | Supplied 12/12 manual pass lacks per-check platform/build metadata, while an intermittent overlay failure remains unresolved. | Preserve the checklist, identify environment/evidence, and record failures alongside passes. | Yes for claiming intermittent overlay visibility is resolved; otherwise no. |

### Skip breakdown

The actual `-rs` output groups skipped cases by source location (the pytest short summary does not print test function names). The 50 cases reconcile as follows. Each counted test should be individually considered; parametrized cases at one source location are separate node IDs.

| Source location / node family | Cases | Classification | Recommendation and active coverage |
|---|---:|---|---|
| `test_gui.py` skip-marked functions at original lines 41, 187, 356, 368, 387, 426, 517, 561, 614, 813, 892, 1100, 1171, 1194, 1257, 1332, 1414, 1469, 1497, 1527, 1571, 1611, 1704, 1728, 1787, 1809, 1838, 1922, 2024, 2074, 2219, 2661 | 32 | Obsolete removed functionality | Removed. Active `test_gui.py` and `test_qt_camera.py` continue covering retained settings, diagnostics, calibration, camera, persistence and recovery behavior. |
| `test_game_gui.py` skip-marked functions at original lines 34, 79, 138, 198, 222, 265, 297, 312 (line 297 parametrized twice) | 9 | Obsolete removed functionality | Removed. Retained game config, stage, session and geometry logic remains covered by `test_game_config.py`, `test_game_stages.py`, `test_generic_session.py`, and `test_geometry.py`. |
| `test_gui_artwork_integration.py` lifecycle and overlapping-layer tests (formerly skipped at lines 305, 378) | 2 | Supported functionality requiring replacement coverage | Migrated and active. `test_target_library_widget_lifecycle_navigation_and_home_refresh` and `test_overlapping_layer_rebuild_survives_navigation_and_shutdown` pass. Updated stale expectations for built-in presets and removed Home navigation. |
| `test_artwork_prototype.py` source-coordinate test, zoom 1.0 and 1.6 (formerly line 69) | 2 | Supported functionality requiring replacement coverage | Superseded by active `test_target_library_draw_edit_save_reload_keeps_source_coordinates` at both zooms. It checks source-derived viewport clicks, source pixel points, undo/redo, save/reload and unchanged image hash. Removed the old skipped prototype case. |
| `test_artwork_prototype.py` object-properties/group/cutout/persistence and overlapping-layer selection/visibility/lock tests (formerly lines 172, 274) | 2 | Supported functionality requiring replacement coverage | Superseded by active `test_target_library_object_properties_group_cutout_and_persistence`, `test_target_library_layers_selection_visibility_and_lock`, and `test_target_library_layer_context_menu_groups_and_preserves_locked_geometry`. Removed the two skipped prototype functions after focused replacements passed. |
| `test_simple_drill.py` ordered progress case (formerly line 42) | 1 | Supported functionality requiring replacement coverage | Migrated and active. It verifies body→A and head→A-head order, an out-of-order shot consuming a slot, and completion of the valid sequence. Expectations derive from `2 body + 1 head` and current aliases. |
| `test_persisted_settings.py:171` and `test_security_hardening.py:46` (one case each) | 2 | Legitimate environment-dependent skip | Retain. The Windows runner denied symlink creation with WinError 1314. These tests exercise symlink escape protection when the host permits creating the required link. |

Before migration, the remaining nine skips were two Target Library lifecycle cases, four artwork prototype cases, one simple-drill ordered-progress case and two symlink-capability cases. All seven supported cases now have active coverage; the full suite has **two skips**, both legitimate symlink-capability checks. The operator-reported 12-check manual acceptance checklist is recorded in `DESIGN.md` under “Operator-reported manual acceptance (2026-12-31)”; it includes unit labels/conversions, resize and reposition idempotence, save/reopen, Relock/Pan behavior, crosshair appearance, and physical IDPA overlay stability during zoom/pan. The intermittent overlay visibility failure remains unresolved.

### High — large dormant GUI test inventory

Before removal, `src/tests/test_gui.py` had 32 skipped cases with the reason `Home/Play/diagnostics pages removed`; `src/tests/test_game_gui.py` had nine skipped cases because the Game editor was removed. These were historical tests, not executable coverage of the current interface. They have now been removed after review of the adjacent active GUI, settings, camera, persistence, session and game-model tests. The two skipped lifecycle tests in `test_gui_artwork_integration.py` remain because Target Library/layer behavior is supported and requires replacement coverage.

The other static skips before migration included three artwork prototype functions and one simple-drill function. The artwork cases now have current-interface replacements; the simple-drill case is active. The only remaining collected skips are the two runtime symlink capability checks in `test_security_hardening.py` and `test_persisted_settings.py`, which are justified when host policy denies symlink creation.

### High — hardware and platform confidence is uneven

The default tests use synthetic images/audio and mocks (CONTRIBUTING.md, Development). CI runs full synthetic tests on macOS 15 and Ubuntu 24.04, offscreen GUI tests on Windows 2022, and dependency/import checks on Ubuntu ARM64 (`.github/workflows/tests.yml`). ARM64 does not run the suite or a camera session; Raspberry Pi camera, audio, permissions, desktop integration, and reconnect behavior remain unverified. Windows excludes `test_gui.py` from its base run and runs that file separately with Qt; the newer ArtworkEditor integration file is not explicitly included in that GUI-only command, although the broad suite invocation may collect it if GUI dependencies are present. Make platform coverage explicit and consistent, and retain manual hardware evidence as a separate gate.

The app has multiple native camera backends and audio/video timing paths. Mocked device enumeration or synthetic frames prove state logic, not driver negotiation, delivered formats, camera release, or physical overlay alignment. CI and reports should state this limit plainly. The 12 successful manual checks are valuable evidence, but their per-check names, platform/build identity, and result artifacts are not included in the supplied baseline. Keep a dated checklist or log so a future maintainer can reproduce exactly what passed.

### High — stale fixture assumptions can validate the wrong geometry

Target Library geometry uses different point contracts: circles store center then edge/radius, rectangles use opposite corners, and polygons use vertices. See `src/opendryfire/artwork_geometry.py` validation, `ArtworkEditor._bounds` and rendering in `src/opendryfire/artwork_editor.py`, and backend round-trip cases in `src/tests/test_artwork.py`. A fixture that encodes a circle as bounding-box corners can produce plausible but incorrect centers and dimensions. Audit every geometry fixture against its kind contract and derive expected centers, radii, scales, and transformed coordinates independently before asserting them.

Active geometry-contract coverage now includes circle center/radius bounds, rectangle opposite corners and center-preserving physical resize, polygon bounds and independent-axis scaling about its center, signed offsets and reverse conversion, repeated resize/reposition idempotence, coordinate-frame forward/inverse round trips, and source image/geometry stability during unit changes. The added independent-axis backend assertions derive `10 mm / 0.5 mm-per-pixel = 20 px`, `10 mm / 1.0 mm-per-pixel = 10 px`, and translation from fixture centers algebraically. This does not add 1:5 physical alignment validation; existing scaled-target behavior remains unchanged.

### Medium — GUI tests mix real interaction with direct state mutation and mocks

`test_gui_artwork_integration.py` uses actual widgets for drawing flows, but also calls editor methods directly and writes QLineEdit/QComboBox values programmatically. This is appropriate for deterministic calculation coverage, but it does not prove that a normal user can reach the same state through mouse clicks, dialogs, keyboard focus, and confirmation prompts. Several workflow dialogs are monkeypatched, so cancellation, validation, and confirmation ordering can be under-tested. Keep direct tests for precise math; add a small number of end-to-end interaction tests for import, measurement confirmation, resize/reposition, undo, save/reload, and calibration handoff.

The test suite has broad mocks for camera listing, GUI preferences, file selection, and message boxes. Mocks isolate deterministic behavior but can conceal mismatches at integration boundaries. Prefer narrow fakes that honor real return types and add tests for error/cancel results. Review repeated lifecycle and preset CRUD cases across `test_gui.py`, `test_game_gui.py`, and `test_gui_artwork_integration.py` before consolidating; do not remove distinct safety, recovery, or persistence assertions merely because test names overlap.

### Medium — isolation is good in recent tests, mixed across legacy coverage

The Target Library `integrated` fixture patches `artwork.Path.home`, preference/session paths, and preset roots to `tmp_path` (`test_gui_artwork_integration.py`). This protects `~/.dryfire` for these tests. Other tests rely on temporary paths or monkeypatches, while broad test processes can still share QApplication state and environment-level Qt settings. Preserve the repository rule that user profiles, vaults, logs, and captures are user data. Review every test that writes through default paths; use disposable profiles and unique temporary directories. Ensure subprocess tests inherit isolated paths and clean up spawned processes. The working tree currently contains many untracked `.pytest-*` directories and logs; the audit itself does not remove these user/worktree artifacts.

### Medium — timing and warnings need ownership and reproducibility

The supplied baseline reports 13 warnings, all summarized in the retained run log as a NumPy 2.5 deprecation from `sounddevice` assigning `data.shape`, with warning counts spread across audio-using tests. This is currently a dependency warning rather than evidence of an OpenDryFire regression. Track it against the upstream dependency and avoid broad warning suppression.

GUI and camera tests can be sensitive to Qt event processing, delayed worker startup, and shutdown. Tests should synchronize on explicit state/signals with bounded timeouts rather than rely on arbitrary sleeps. CI runs on hosted runners, but the baseline summary alone does not establish repeat-run stability. Record duration/outcomes across repeated CI runs and isolate slow/flaky tests before increasing timeouts. Keep faulthandler timeouts and unique basetemp for local Qt runs.

### Medium — assertions sometimes verify outputs without user-visible invariants

Many backend tests assert exact structures and error paths, while some GUI coverage checks widget state or private attributes. Private-state checks are useful for mathematical invariants but can miss persistence, labels, and user-facing status. For each behavior, pair calculation assertions with a visible result or saved/reloaded representation where practical. In particular, unit tests should assert both axis-specific numeric conversion and that switching units does not mutate source geometry; reposition tests should assert resulting centers, dimensions, selected unit, refreshed input fields, report labels, idempotence, and saved state when saving is in scope.

## Coverage and CI map

- Core analysis: synthetic frame/audio tests cover detection, timing, scoring, calibration, plans, sessions, persistence, and CLI behavior under `src/tests`.
- Artwork model: `test_artwork.py` and geometry tests cover serialization, validation, and backend geometry; GUI-specific behavior is in `test_gui_artwork_integration.py`.
- Qt: `test_gui.py`, `test_game_gui.py`, `test_qt_camera.py`, and ArtworkEditor integration tests exercise widget/controller behavior with offscreen Qt and fakes.
- CI: macOS/Linux full synthetic suite plus CLI checks; Windows dependency checks and separate offscreen GUI run; ARM64 dependency/import checks only. No CI job qualifies actual camera hardware or physical target overlays.
- Regression results: **410 passed, 50 skipped** before cleanup; **410 passed, 9 skipped** after obsolete GUI removals; **417 passed, 3 skipped, 13 warnings** after artwork migrations; **418 passed, 2 skipped, 13 warnings** after simple-drill migration; **420 passed, 2 skipped, 13 warnings** after geometry-contract coverage. None is hardware qualification.

## Prioritized remediation plan

1. **Reconcile skips (P0).** Inventory all 50 collected skipped cases by node ID. Replace stale removed-page tests with current equivalent coverage where behavior remains supported; delete or quarantine obsolete tests with explicit rationale. Retain only justified environment-dependent skips. Add a CI summary that makes skip counts visible and detects unexpected growth.
2. **Lock geometry contracts (P0).** Add independent model/backend tests for circle center/radius, rectangle corner ordering, polygon scaling, X/Y physical conversion, signed offsets, and repeat application. Review expected values by hand from fixture measurements; keep source geometry unchanged during unit display changes.
3. **Close platform execution gaps (P1).** Run the current GUI integration file in the Windows GUI job, execute the synthetic suite on ARM64 where dependencies permit, and keep Raspberry Pi native camera/audio acceptance as a separate documented hardware task. Do not describe ARM dependency checks as Pi validation.
4. **Strengthen user-flow coverage (P1).** Add minimal real-widget flows for import, measure, confirm scale, edit, undo, save/reload, and recalibrate. Retain focused direct method tests for precise numerical edge cases. Reduce mocks only where a real widget boundary can be exercised deterministically.
5. **Improve isolation and test diagnostics (P1).** Audit default-path writes and subprocess cleanup; use disposable profiles and unique temp roots. Replace sleep-based synchronization with bounded condition/event waits. Record per-test durations and repeat-run flakes.
6. **Triage warnings and duplication (P2).** Track the `sounddevice`/NumPy deprecation upstream; do not suppress it globally. Compare tests by behavior and remove duplication only after preserving distinct failure and recovery cases.
7. **Make manual acceptance reproducible (P2).** Store the 12-check checklist with date, OS/device/software identity, steps, and evidence pointers. Continue to record failures alongside passes so successful runs do not erase unresolved intermittent behavior.

## Audit limits

This is a repository and supplied-results audit, not a fresh full-suite execution or hardware session. The test count and 12/12 manual result are accepted as the user-provided baseline. The exact identities of the 12 manual checks were not provided, so this report does not infer them.


### User-data and worktree integrity evidence (2026-12-31)

Read-only SHA-256 inventories of `C:\Users\usafp\.dryfire` were captured
before and after the isolated full regression. Both contained 13 files with
matching relative paths, lengths and hashes; no net file creation, deletion or
content change was observed. The disposable HOME/USERPROFILE used for pytest
was empty after the run. `HOME`, `USERPROFILE`, `HOMEDRIVE` and `HOMEPATH`
pointed to that disposable profile, Qt was offscreen, and pytest used a unique
basetemp. Source inspection found no subprocess creation in `src/tests`, so
subprocess environment inheritance is not exercised by this suite. Application
data writes reviewed here use `tmp_path` or explicit monkeypatched roots.

No prior SHA-256 baseline for the current 13 files was found in available
engineering records. Their historical integrity therefore cannot be
established individually; the before/after comparison establishes only that
this run caused no net changes. The inventory covers regular files, not empty
directory changes or transient create-then-delete activity. Read-only Git
verification found the unrelated root `feature/auto-lock` worktree clean and
unchanged. Existing worktree-local `.pytest-*` artifacts were left untouched.
No confirmed isolation defect required code changes; remaining limitations are
the absence of a subprocess environment test and automated profile-inventory
check in CI.
