"""Build a clean, identifiable Windows x64 portable directory."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import subprocess
import sys
import tomllib
from importlib.metadata import version as distribution_version
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "packaging" / "opendryfire.spec"
NATIVE_SUFFIXES = {".dll", ".exe", ".pyd"}
sys.path.insert(0, str(ROOT / "packaging"))
from source_isolation import isolated_build_environment, validate_runtime


def run_git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_native_inventory(bundle_dir: Path) -> Path:
    inventory_path = bundle_dir / "native-binary-inventory.csv"
    native_files = sorted(
        (path for path in bundle_dir.rglob("*") if path.is_file() and path.suffix.lower() in NATIVE_SUFFIXES),
        key=lambda path: path.relative_to(bundle_dir).as_posix().casefold(),
    )
    if not native_files:
        raise RuntimeError(f"No native binaries found in {bundle_dir}")
    with inventory_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("Path", "Bytes", "SHA256"))
        for path in native_files:
            writer.writerow(
                (
                    path.relative_to(bundle_dir).as_posix(),
                    path.stat().st_size,
                    sha256(path),
                )
            )
    return inventory_path


def main() -> int:
    if sys.platform != "win32" or platform.machine().casefold() not in {"amd64", "x86_64"}:
        raise SystemExit("The portable build must run on Windows x64; PyInstaller does not cross-compile.")

    # Check the live interpreter before reading or analyzing any application
    # module. This catches both environment-injected paths and stale editable
    # installs, and checks the CLI and GUI module origins independently.
    module_origins = validate_runtime(ROOT, ROOT / "src")
    for name, origin in module_origins.items():
        print(f"Approved import origin: {name} -> {origin}")

    status = run_git("status", "--porcelain=v1", "--untracked-files=all")
    if status:
        raise SystemExit("Refusing a non-clean source tree; commit packaging changes before building.")
    source_commit = run_git("rev-parse", "HEAD")
    source_ref = run_git("branch", "--show-current") or None

    with (ROOT / "pyproject.toml").open("rb") as stream:
        project = tomllib.load(stream)["project"]
    app_version = project["version"]
    build_id = f"{app_version}-{source_commit[:12]}"
    dist_root = ROOT / "dist" / f"p7-portable-{build_id}"
    work_root = ROOT / "build" / "pyinstaller" / build_id
    bundle_dir = dist_root / "OpenDryFire"
    if dist_root.exists() or work_root.exists():
        raise SystemExit(f"Build output already exists; preserve it and choose a fresh build id: {dist_root}")

    dist_root.mkdir(parents=True)
    environment = isolated_build_environment(
        os.environ.copy(), ROOT / "build" / "pyinstaller-config"
    )
    command = [
        sys.executable,
        "-I",
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--distpath",
        str(dist_root),
        "--workpath",
        str(work_root),
        str(SPEC),
    ]
    subprocess.run(command, cwd=ROOT, env=environment, check=True)
    if not bundle_dir.is_dir():
        raise RuntimeError(f"PyInstaller did not create the expected onedir bundle: {bundle_dir}")

    release_info = {
        "application": project["name"],
        "version": app_version,
        "source_commit": source_commit,
        "source_ref": source_ref,
        "source_tree_clean": True,
        "target": "windows-x86_64",
        "layout": "pyinstaller-onedir",
        "python_version": platform.python_version(),
        "pyinstaller_version": distribution_version("pyinstaller"),
    }
    (bundle_dir / "release-info.json").write_text(
        json.dumps(release_info, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    inventory = write_native_inventory(bundle_dir)
    print(f"Portable bundle: {bundle_dir}")
    print(f"Release metadata: {bundle_dir / 'release-info.json'}")
    print(f"Fresh native-binary inventory: {inventory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
