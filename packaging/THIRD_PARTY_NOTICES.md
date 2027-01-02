# OpenDryFire Windows Portable: Third-Party Notices

This document is for OpenDryFire 0.1.0 Windows x64, source commit
`6bc5b049c89cd5347d2884e24adfd465735b97ce` (identity from the bundle's
`release-info.json`). It remains incomplete for distribution because several
artifact-specific license, source, and authorization checks listed below are
open.

## OpenDryFire

OpenDryFire is licensed under the Apache License, Version 2.0. A copy is
provided as `LICENSE`. The project attribution notice is in `NOTICE`.

## Qt and Qt for Python

The proposed distribution basis for Qt 6.12.1 and PySide6 6.12.1 is the GNU
Lesser General Public License, version 3. The collected Qt and PySide license
text provenance is recorded in `packaging/licenses/PROVENANCE-MANIFEST.txt`.
The distribution must include readable copies of the applicable license texts
and the copyright/attribution notices for the exact bundled components.

The source review records LGPL license-text provenance and Qt/PySide source
attribution. This bundle's inventory is
`native-binary-inventory.csv` (193 lines including its header). No completed
row-level mapping from every Qt/PySide binary hash to applicable license,
notices, corresponding source and patches is established here; complete that
mapping and verify the notice/license files inside the artifact.

## Other bundled components

The artifact inventory is the component list for this bundle. The established
review identifies provenance for OpenCV/third-party notices, SciPy, PortAudio
and ASIO attribution, Python, PyInstaller, FFmpeg and several Qt modules, but
also records unresolved OpenSSL, libffi, OpenBLAS/GCC runtime provenance and
pending DLL-to-source correspondence. Reconcile each applicable entry against
the shipped inventory and include its required notice/license text. Do not
infer that a development-wheel file is present in this bundle.

## Corresponding source and recipient rights

For LGPL-covered Qt/PySide libraries in this bundle, corresponding source
including applicable modifications, or a compliant written offer for that
source, must accompany the distribution. The source set and its revisions,
patches, and recipient-facing access method are **pending artifact-specific
completion**. Local source archives are not a public source offer.

Recipients must be able to modify and replace the LGPL libraries and use the
modified replacements with OpenDryFire. The final distribution must document
the practical replacement/relaunch procedure and provide any installation
information required for that process. Those steps have not yet been verified
against a final portable bundle.

## Artifact-specific completion fields

- Bundle version and source commit: **OpenDryFire 0.1.0; `6bc5b049c89cd5347d2884e24adfd465735b97ce`**
- Native inventory: **present** as `native-binary-inventory.csv`; its
  component-to-license/provenance reconciliation is incomplete.
- Complete component-to-license/notice schedule: **pending row-level
  reconciliation**, including unresolved native provenance noted above.
- Corresponding-source URL or compliant written offer, revisions and patches:
  **pending**
- LGPL library replacement/relaunch procedure and verification: **pending**;
  document paths and test modified-library replacement/relaunch.
- Required installation information: **pending final-bundle determination**
- Separate redistribution authorization for any applicable components,
  including ASIO and Microsoft runtime files: **pending**; establish whether
  ASIO is present/used and tie Microsoft runtime files to the documented
  license grant and eligible redistributable list.

This document does not itself establish permission to redistribute any
component whose applicable terms or authorization remain unresolved.
