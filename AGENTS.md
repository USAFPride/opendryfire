# Working on opendryfire

Read [CONTRIBUTING.md](CONTRIBUTING.md) for review expectations, [README.md](README.md)
for the user workflow and [CLAUDE.md](CLAUDE.md) for the module map. Consult the
relevant [design notes](docs/DESIGN.md) before changing behavior. The
[engineering audit](docs/ENGINEERING_AUDIT.md) records evidence and open questions.

## Change review

- Check Git status first. Preserve unrelated work and keep the diff focused.
- Explain threshold changes with measurements. Update the design notes when
  the reasoning changes. Reject unreliable measurements with actionable errors.
- Keep the safety language intact. The software scores dry fire. It cannot
  verify that a firearm is unloaded or make practice safe.
- Preserve Apache-2.0, [LICENSE](LICENSE), [NOTICE](NOTICE) and Aysar Khalid's
  attribution. Contributions use the same license. Review new dependencies for
  security, platform constraints and redistribution terms.
- Treat `~/.dryfire` and optional vault files as user data. Use temporary
  directories for tests and keep personal logs and captures out of patches.

## Engineering invariants

- Derive timing from beep and click samples on the same audio stream. Use
  video for position and event pairing. Scoring requires both signals.
- Keep calibration points coplanar with the target. Check camera identity
  and delivered format. Convert pixels to printed inches, then apply scale
  once in scoring. Cover this path in `src/tests/test_integration.py`.
- Preserve the detection checks in [CLAUDE.md](CLAUDE.md), including the
  reference dot. A blind detector can produce zero false positives.
- Review both timed and untimed paths for audio or session changes. Keep
  capture active during timed reps, exclude chimes from click detection and
  retain bounded retries for discarded measurements.

## Verification

Use Python 3.12+ and uv. The package is `opendryfire` and the CLI is `dryfire`.

- For documentation, check the diff and run `git diff --check`. Review new
  untracked files separately.
- For dependency changes, review `pyproject.toml` and `uv.lock` together,
  including transitive changes and platform markers. Run `uv lock --check`.
- When execution is in scope, use `uv sync --frozen` with a current lock and
  `uv run pytest src/tests -q`. Add behavior-focused synthetic tests for code
  changes. Reproduce bugs with a failing test before fixing them.
- CI also checks `uv run dryfire --help`, `uv run dryfire plan` and
  `uv run dryfire targets`. Report which checks ran and distinguish synthetic
  coverage from hardware observations. No formatter or linter is configured.
