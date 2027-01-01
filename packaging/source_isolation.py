"""Import-path checks for reproducible PyInstaller builds."""

from __future__ import annotations

import importlib.util
import site
import sys
import sysconfig
from pathlib import Path
from typing import Iterable


def _resolved(value: str | Path, *, cwd: Path) -> Path:
    path = Path(value) if value else cwd
    return path.resolve()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def approved_import_roots(project_root: Path) -> tuple[Path, ...]:
    """Return only the checkout, active interpreter, stdlib, and installed deps."""
    roots = [project_root.resolve(), Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()]
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        configured = sysconfig.get_path(key)
        if configured:
            roots.append(Path(configured).resolve())
    for configured in site.getsitepackages():
        roots.append(Path(configured).resolve())
    return tuple(dict.fromkeys(roots))


def validate_import_paths(
    import_paths: Iterable[str | Path],
    *,
    project_root: Path,
    cwd: Path | None = None,
) -> None:
    """Reject search roots outside the checkout and its active Python install."""
    working_directory = (cwd or Path.cwd()).resolve()
    roots = approved_import_roots(project_root)
    rejected = []
    for entry in import_paths:
        candidate = _resolved(entry, cwd=working_directory)
        if not any(_inside(candidate, root) for root in roots):
            rejected.append(candidate)
    if rejected:
        rendered = "\n  ".join(str(path) for path in rejected)
        raise RuntimeError(
            "Unapproved Python import path(s) detected; refusing PyInstaller build:\n  "
            + rendered
        )


def validate_module_origins(
    module_names: Iterable[str],
    *,
    app_source: Path,
) -> dict[str, Path]:
    """Require requested application modules to resolve from this checkout."""
    source_root = app_source.resolve()
    origins: dict[str, Path] = {}
    for name in module_names:
        spec = importlib.util.find_spec(name)
        if spec is None or spec.origin is None or spec.origin in {"built-in", "frozen"}:
            raise RuntimeError(f"Could not establish a filesystem origin for {name}")
        origin = Path(spec.origin).resolve()
        if not _inside(origin, source_root):
            raise RuntimeError(
                f"Application module {name} resolves outside the approved source tree: {origin}"
            )
        origins[name] = origin
    return origins


def validate_runtime(project_root: Path, app_source: Path) -> dict[str, Path]:
    """Validate active interpreter paths and both application entry modules."""
    validate_import_paths(sys.path, project_root=project_root)
    return validate_module_origins(
        ("opendryfire", "opendryfire.cli", "opendryfire.gui"),
        app_source=app_source,
    )


def isolated_build_environment(environment: dict[str, str], config_dir: Path) -> dict[str, str]:
    """Drop Python path injection variables and set a private PyInstaller cache."""
    isolated = {
        key: value
        for key, value in environment.items()
        if not key.upper().startswith("PYTHON")
    }
    isolated["PYINSTALLER_CONFIG_DIR"] = str(config_dir.resolve())
    return isolated
