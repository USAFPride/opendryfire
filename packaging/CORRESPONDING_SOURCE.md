# OpenDryFire Windows Portable: Corresponding Source

**Recipient source access:** the complete version-matched source archives
listed below are available from Qt's official download service. The links are
the recipient-access mechanism; the source is not embedded in the application
directory. Preserve these URLs and archive identities with every copy of the
bundle. Qt's archive listing currently exposes the 6.12.1 source archives;
availability must be maintained for recipients for the applicable LGPL
period. This is direct source access, not a written-offer substitute.

For each distributed Windows x64 bundle, complete and publish this document
with the exact Qt/PySide LGPL-covered library set, corresponding source
revisions, all applicable patches or modifications, and a stable recipient
access method. If using a written offer instead of direct source access,
replace this status with the complete offer terms and fulfillment contact or
process before distribution.

## Required per-bundle information

- Bundle version and source commit: **OpenDryFire 0.1.0; `6bc5b049c89cd5347d2884e24adfd465735b97ce`**
  (from this artifact's `release-info.json`; target `windows-x86_64`)
- Inventory: `dist/p7-portable-0.1.0-6bc5b049c89c/OpenDryFire/native-binary-inventory.csv`
  (193 lines including header; use the file shipped with the exact bundle)
- Qt framework source (candidate corresponding source for Qt 6.12.1 modules):
  `qt-everywhere-src-6.12.1.tar.xz`, official URL
  <https://download.qt.io/official_releases/qt/6.12/6.12.1/single/qt-everywhere-src-6.12.1.tar.xz>,
  SHA-256 `cedb7a6dd4aec5d1c9d03df46028a523c9a274869528a6f3041667f47d14966f`.
  The hash is recorded as verified against Qt Project `.meta4` in the
  compliance source manifest. This one Qt source archive covers multiple Qt
  module binaries; a separate archive per DLL is not required where the
  module mapping is established.
- PySide/Shiboken source (candidate corresponding source for PySide6 6.12.1
  and shiboken6 6.12.1): `pyside-setup-everywhere-src-6.12.1.tar.xz`, official
  URL
  <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz>,
  SHA-256 `0aa1cc6fccad1a3d326c01a793597d2c7cc9c81a9da2c2dd37e5d0bab04f2300`.
  This single archive contains PySide and Shiboken source; the recorded
  collection index identifies exact source members and attribution files.
- Source revision/build identity: both archives are version-matched to 6.12.1.
  The installed wheel metadata identifies PySide6-Essentials and shiboken6
  6.12.1 and declares `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`. The
  proposed distribution path selects LGPLv3. Exact source commits/build
  configuration corresponding to the artifact's compiled Qt/PySide binaries
  are **not established by the existing records**.
- Applicable modifications and patches: the artifact's `packaging/source_isolation.py`
  packaging path rejects external project imports and checks that
  `opendryfire`, `opendryfire.cli`, and `opendryfire.gui` resolve inside this
  checkout. This establishes OpenDryFire application-source origin, not Qt
  wheel build patches. The official version-matched Qt and PySide source
  archives are the complete upstream source releases; the available project
  records contain no Qt/PySide downstream patch set. No Qt/PySide patch is
  documented as applied to this artifact. If Qt later identifies a wheel
  patch, add that patch to the source access set.
- Recipient-facing source access: **provided by the two official archive URLs
  above**, with SHA-256 identities for integrity. Retain the archives or
  verify that the URLs remain available for recipients; if relying on project
  hosting, mirror both archives and their hashes at a stable public location.
- Installation information under LGPLv3 section 4(e): this applies only when
  GPLv3 section 6 would otherwise require installation information and only
  to the extent needed to install and execute the modified combined work.
  Existing evidence describes a conventional Windows x64 onedir application
  and establishes no locked device, secure boot signing requirement, or other
  installation restriction. No additional key or privileged installation
  information is currently identified. Reassess if the distribution channel
  or target Windows policy imposes such a restriction.
- Recipient replacement/relaunch procedure: use the onedir bundle at
  `dist/p7-portable-0.1.0-6bc5b049c89c/OpenDryFire`. Launchers are
  `dryfire.exe` and `dryfire-gui.exe`. Qt/PySide libraries and plugins are
  separate files under `_internal`, including `_internal/PySide6` and
  `_internal/PySide6/plugins`. Preserve relative paths. Back up the original
  DLL, replace it with a modified interface-compatible version for the same
  Qt/PySide 6.12.1 ABI, architecture and dependencies, then launch
  `dryfire-gui.exe` from the bundle directory. Restore the original DLL from
  the backup to return to the distributed build. Use the inventory for exact
  filenames and original hashes.

  The PyInstaller configuration uses an onedir `COLLECT` layout. No
  application-level signature, checksum or integrity check that prevents
  compatible library replacement is present in the reviewed packaging
  configuration. This is the shared-library mechanism described by LGPLv3
  section 4(d)(1). Modified-library execution is **untested**; that is
  optional engineering verification, not evidence of statutory
  noncompliance.

The repository retains Qt 6.12.1 source-module attribution records (94 files)
and PySide/Shiboken 6.12.1 source records (five files), with exact archive
member hashes in the collection indexes. OpenCV FFmpeg source/binary
correspondence is documented separately in the engineering audit and is not
part of this Qt/PySide source set. The onedir replacement procedure and
section 4(e) assessment are documented above. No actual restriction requiring
additional installation information is established by current evidence. If
Qt/PySide publishes artifact-specific patches or different source revisions
for these wheels, add those materials and revise this notice.
