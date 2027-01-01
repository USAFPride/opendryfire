# Third-party notices

OpenDryFire source is licensed under Apache License 2.0. See the repository
[`LICENSE`](../LICENSE) and [`NOTICE`](../NOTICE); the attribution in `NOTICE`
must accompany any redistribution of this source.

The Windows GUI and CLI dependency set includes third-party components. The
following is the source-level notice index for this release-preparation
checkpoint; it is not a substitute for the complete license texts or the
artifact-specific native-binary inventory.

| Component | License / notice source |
| --- | --- |
| NumPy and bundled numerical components | BSD-3-Clause and component licenses; preserve the wheel's `dist-info/licenses` contents and bundled-library notices. |
| OpenCV Python wheel | MIT for the wrapper, Apache-2.0 for OpenCV, LGPL-2.1 for FFmpeg, and additional component terms; preserve `cv2/LICENSE.txt` and `cv2/LICENSE-3RD-PARTY.txt`. |
| SciPy | Modified BSD-3-Clause plus separately licensed bundled components; include the exact wheel's license files. |
| sounddevice / PortAudio | MIT; preserve both notices for redistributed copies. |
| PySide6 Essentials, Addons, and shiboken6 | Their published license expression is LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only; Qt commercial terms are a separate option. See each exact wheel's license directory and Qt's [LGPL obligations](https://www.qt.io/development/open-source-lgpl-obligations). |
| Qt Multimedia FFmpeg libraries | LGPL-2.1 and additional bundled-component notices; identify and include the terms for the exact DLLs collected. |
| PyInstaller | GPL-2.0-or-later with the bootloader exception; generated output has its own application/dependency licensing. See [PyInstaller licensing](https://pyinstaller.org/en/stable/license.html). |

The release team prefers the LGPLv3 route for Qt while retaining Apache-2.0
for OpenDryFire. The selected PySide Essentials/Addons wheels and shiboken
publish LGPLv3 as an available license option. No GPL-only Qt module was
identified in the selected Essentials/Addons package metadata. However,
package metadata does not establish the license of each collected Qt plugin or
native dependency; Qt's module inventory and the final PyInstaller inventory
must be checked before release. The current spec requests Qt Windows platform
and Multimedia plugin groups, whose actual files must be reviewed individually.

The current PySide wheel's `LicenseRef-Qt-Commercial.txt` is not itself proof
that OpenDryFire has selected or complied with either Qt commercial terms or
the open-source terms. Before distributing a Windows bundle, the release owner
must record that choice and include all applicable full license texts and
notices. For an LGPL route, provide the corresponding Qt/PySide source or
valid source offer, preserve users' rights to replace/relink the libraries,
and document any applicable installation information. Verify those rights
against the final PyInstaller layout and the actual distribution method.
For LGPLv3, ship a copy of the LGPLv3 text, prominent Qt/PySide attribution
and license notice, and version-matched corresponding source for the Qt,
PySide, shiboken, and covered third-party library binaries, including OpenDryFire
modifications (none are currently recorded). Qt's guidance says the source
must be under the distributor's control; a bare upstream source link is not
enough. The Windows onedir layout keeps DLLs separate and is a plausible
replacement mechanism, but replacement and relaunch must be tested on the
actual artifact. Provide instructions for replacing libraries and running the
relinked application, plus installation information if required by the LGPL
and the product's distribution circumstances. Preserve Apache-2.0 `LICENSE`
and `NOTICE` unchanged.

No third-party native binaries are included in this source notice index. The
release's generated native inventory must map each shipped binary to its
component and license materials before distribution.
