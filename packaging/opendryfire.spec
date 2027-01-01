"""Windows x64 PyInstaller onedir bundle for the current application."""

from importlib.util import find_spec
from pathlib import Path
import sys
import os

SPEC_DIR = Path(SPECPATH).resolve()
ROOT = SPEC_DIR.parent
sys.path.insert(0, str(SPEC_DIR))
from source_isolation import validate_runtime

validate_runtime(ROOT, ROOT / "src")

from PyInstaller.utils.hooks import collect_submodules
from PySide6.QtCore import QLibraryInfo

PACKAGE_DIR = ROOT / "src" / "opendryfire"
CLI_ENTRY = SPEC_DIR / "cli_entry.py"
GUI_ENTRY = SPEC_DIR / "gui_entry.py"
PLANS_DIR = PACKAGE_DIR / "plans"
DATA_DIR = PACKAGE_DIR / "data"
DOCS_DIR = ROOT / "docs"
LICENSE_DIR = ROOT / "packaging" / "licenses"
PROJECT_NOTICE = ROOT / "NOTICE"
THIRD_PARTY_NOTICE = DOCS_DIR / "THIRD_PARTY_NOTICES.md"
SECURITY_NOTICE = DOCS_DIR / "RELEASE_SECURITY_NOTICE.md"

required_inputs = (
    CLI_ENTRY,
    GUI_ENTRY,
    PLANS_DIR / "lean-track.toml",
    DATA_DIR / "idpa.png",
    DATA_DIR / "idpa-factory-preset.json",
    DATA_DIR / "uspsa.png",
    LICENSE_DIR,
    PROJECT_NOTICE,
    THIRD_PARTY_NOTICE,
    SECURITY_NOTICE,
)
for required in required_inputs:
    if not required.exists():
        raise FileNotFoundError(f"Required packaging input is missing: {required}")

# These are the only non-code application inputs included in the bundle.
# They are repository resources, never files from ~/.dryfire or a user profile.
app_datas = [
    (str(PLANS_DIR), "opendryfire/plans"),
    (str(DATA_DIR), "opendryfire/data"),
    (str(LICENSE_DIR), "licenses"),
    (str(PROJECT_NOTICE), "licenses"),
    (str(THIRD_PARTY_NOTICE), "licenses/THIRD_PARTY_NOTICES.md"),
    (str(SECURITY_NOTICE), "docs/RELEASE_SECURITY_NOTICE.md"),
]

pyside_spec = find_spec("PySide6")
if pyside_spec is None or pyside_spec.origin is None:
    raise RuntimeError("PySide6 is required; build with the gui extra")
pyside_dir = Path(pyside_spec.origin).resolve().parent
qt_plugins_dir = Path(
    QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)
).resolve()
try:
    plugin_relative_dir = qt_plugins_dir.relative_to(pyside_dir)
except ValueError as exc:
    raise RuntimeError(
        f"Qt plugin directory is outside the installed PySide6 package: {qt_plugins_dir}"
    ) from exc

# PyInstaller's Qt hooks collect Qt libraries. Explicitly add the platform and
# Multimedia plugin DLLs too, so the Windows widget platform and FFmpeg camera
# backend are present in the portable directory.
qt_plugin_binaries = []
for plugin_group in ("platforms", "multimedia"):
    plugin_dir = qt_plugins_dir / plugin_group
    plugins = sorted(plugin_dir.glob("*.dll")) if plugin_dir.is_dir() else []
    if not plugins:
        raise RuntimeError(f"No Qt {plugin_group} plugin DLLs found in {plugin_dir}")
    qt_plugin_binaries.extend(
        (
            str(plugin),
            (Path("PySide6") / plugin_relative_dir / plugin_group).as_posix(),
        )
        for plugin in plugins
    )

qt_hiddenimports = collect_submodules("PySide6.QtMultimedia")
application_hiddenimports = ["scipy._external.array_api_compat.numpy.fft"]

cli_analysis = Analysis(
    [str(CLI_ENTRY)],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=app_datas,
    hiddenimports=application_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "_pytest"],
    noarchive=False,
    optimize=0,
)
gui_analysis = Analysis(
    [str(GUI_ENTRY)],
    pathex=[str(ROOT / "src")],
    binaries=qt_plugin_binaries,
    datas=app_datas,
    hiddenimports=qt_hiddenimports + application_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "_pytest"],
    noarchive=False,
    optimize=0,
)

# Exclude unused Qt Virtual Keyboard (GPLv3/commercial only)
gui_analysis.binaries = [x for x in gui_analysis.binaries if 'VirtualKeyboard' not in x[0] and 'qtvirtualkeyboard' not in x[0].lower()]
gui_analysis.datas = [x for x in gui_analysis.datas if 'VirtualKeyboard' not in x[0] and 'qtvirtualkeyboard' not in x[0].lower()]
cli_analysis.binaries = [x for x in cli_analysis.binaries if 'VirtualKeyboard' not in x[0] and 'qtvirtualkeyboard' not in x[0].lower()]
cli_analysis.datas = [x for x in cli_analysis.datas if 'VirtualKeyboard' not in x[0] and 'qtvirtualkeyboard' not in x[0].lower()]

# Exclude unused ASIO-enabled PortAudio DLLs (Steinberg redistribution unresolved;
# application uses sounddevice's default backends only).
_asio_filter = lambda x: 'asio' not in os.path.basename(x[0]).lower()
gui_analysis.binaries = [x for x in gui_analysis.binaries if _asio_filter(x)]
gui_analysis.datas = [x for x in gui_analysis.datas if _asio_filter(x)]
cli_analysis.binaries = [x for x in cli_analysis.binaries if _asio_filter(x)]
cli_analysis.datas = [x for x in cli_analysis.datas if _asio_filter(x)]

cli = EXE(
    PYZ(cli_analysis.pure),
    cli_analysis.scripts,
    [],
    exclude_binaries=True,
    name="dryfire",
    console=True,
)
gui = EXE(
    PYZ(gui_analysis.pure),
    gui_analysis.scripts,
    [],
    exclude_binaries=True,
    name="dryfire-gui",
    console=False,
)
COLLECT(
    cli,
    gui,
    cli_analysis.binaries,
    cli_analysis.datas,
    gui_analysis.binaries,
    gui_analysis.datas,
    name="OpenDryFire",
)
