from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = ROOT / "packaging" / "source_isolation.py"
SPEC = importlib.util.spec_from_file_location("packaging_source_isolation", HELPER_PATH)
assert SPEC is not None and SPEC.loader is not None
source_isolation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(source_isolation)


def test_cli_and_gui_module_origins_are_in_release_source_tree() -> None:
    origins = source_isolation.validate_module_origins(
        ("opendryfire", "opendryfire.cli", "opendryfire.gui"),
        app_source=ROOT / "src",
    )

    assert set(origins) == {"opendryfire", "opendryfire.cli", "opendryfire.gui"}
    assert all(path.is_relative_to((ROOT / "src").resolve()) for path in origins.values())


def test_unrelated_worktree_import_path_is_rejected() -> None:
    unrelated = ROOT.parent / "session-progression-integrity" / "src"

    with pytest.raises(RuntimeError, match="Unapproved Python import path"):
        source_isolation.validate_import_paths(
            [str(ROOT / "src"), str(unrelated)],
            project_root=ROOT,
        )


def test_unrelated_worktree_module_origin_is_rejected(tmp_path: Path) -> None:
    unrelated_source = tmp_path / "session-progression-integrity" / "src"
    package = unrelated_source / "opendryfire"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "cli.py").write_text("", encoding="utf-8")
    (package / "gui.py").write_text("", encoding="utf-8")

    import sys

    cached = {
        name: module
        for name, module in sys.modules.items()
        if name == "opendryfire" or name.startswith("opendryfire.")
    }
    for name in cached:
        del sys.modules[name]
    sys.path.insert(0, str(unrelated_source))
    try:
        with pytest.raises(RuntimeError, match="resolves outside the approved source tree"):
            source_isolation.validate_module_origins(
                ("opendryfire", "opendryfire.cli", "opendryfire.gui"),
                app_source=ROOT / "src",
            )
    finally:
        sys.path.remove(str(unrelated_source))
        for name in tuple(sys.modules):
            if name == "opendryfire" or name.startswith("opendryfire."):
                del sys.modules[name]
        sys.modules.update(cached)


def test_build_environment_removes_python_path_injection() -> None:
    clean = source_isolation.isolated_build_environment(
        {
            "PATH": "unchanged",
            "PYTHONPATH": str(ROOT.parent / "session-progression-integrity" / "src"),
            "PYTHONHOME": "injected",
        },
        ROOT / "build" / "isolated-config",
    )

    assert clean["PATH"] == "unchanged"
    assert not any(key.upper().startswith("PYTHON") for key in clean)
    assert clean["PYINSTALLER_CONFIG_DIR"].endswith("isolated-config")
