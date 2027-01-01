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

## Windows x64 artifact follow-up

The reviewed artifact does contain native Qt and third-party binaries. The
source-level table above must be reconciled against the generated inventory
for each release; it is not a complete artifact bill of materials. Verified
copied license texts and their provenance are indexed in
[`packaging/licenses/PROVENANCE-MANIFEST.txt`](../packaging/licenses/PROVENANCE-MANIFEST.txt).
That manifest records matches to collected Qt/PySide license texts and
installed OpenCV/SciPy wheel files. Exact binary-to-source correspondence is
still unverified.

The reviewed artifact was verified to contain no Qt Virtual Keyboard files.
This resolves the prior component-presence finding for that artifact; the
clean replacement artifact must retain the exclusion.

The exclusion verification covered the reviewed artifact inventory. The
recorded application source has no Virtual Keyboard import or QML use. Keep a
package-content check for `Qt6VirtualKeyboard.dll`,
`plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll`, and any associated
Python extension, QML module, translation, resource, or transitive native
dependency in future replacement builds.

Qt 6.12.1 source attribution records were selectively collected from the
version-matched source archive: 94 files across QtBase, QtDeclarative,
QtMultimedia, and QtImageFormats. PySide/Shiboken 6.12.1 contributed five
source records. Their exact source paths and hashes are in the per-version
collection indexes under `packaging/licenses/Qt-6.12.1/` and
`packaging/licenses/PySide-6.12.1/`, with provenance also recorded in
`packaging/licenses/PROVENANCE-MANIFEST.txt`. These are source-module
attribution records and do not prove correspondence to the compiled artifact.

The reviewed NumPy/SciPy materials identify OpenBLAS, LAPACK, and GCC runtime
notices. The five Qt FFmpeg DLLs each report LGPL 2.1 or later; GPL, nonfree,
and version3 build flags are absent from the inspected metadata. This does not
resolve exact binary/build correspondence or every component-specific notice.
Remaining licensing work includes ASIO disposition, Microsoft runtime
redistribution eligibility for a public binary release, exact
corresponding-source obligations, and verification of LGPL library replacement
and relaunch on the final bundle. Visual Studio 2026 Community 18.13.2 is
installed. Its redistribution grant is conditional, so the specific bundled
Microsoft runtime files and grant requirements must be checked before public
distribution. This remains a public binary release gate, not a local
development blocker.

Before distribution, map every shipped Qt/PySide module and plugin, FFmpeg
library, OpenCV component, Python runtime, numerical native library, audio
library, and Microsoft runtime to its exact license and notices. The aggregate
notice currently in the reviewed artifact does not substitute for applicable
full license texts and copyright notices. FFmpeg build options and precise
binary provenance remain unresolved, so its applicable license and
corresponding-source set are not fully established.

For LGPL-covered libraries, recipients may modify the covered library and
reverse engineer the combined work solely to debug their modifications to that
library, subject to the applicable LGPL terms. Preserve recipients' ability to
replace/relink libraries. Provide the applicable license text, notices, and
corresponding source (including distributor patches) or a compliant source
offer. Provide installation information where the applicable LGPL terms and
distribution circumstances require it. Test replacement and relaunch using a
copy of the final Windows onedir bundle. These obligations are distinct from
Virtual Keyboard's GPL/commercial issue.

## Corresponding-source availability

The compliance collection contains version-named Qt 6.12.1, PySide 6.12.1,
FFmpeg 9.0.2, OpenCV Python 5.1.0.95, and SciPy 1.18.0 source archives. The
Qt/PySide archive checksums and source provenance are in the external
`C:\Users\usafp\Documents\OpenDryFire-Compliance\windows-x64\SOURCE-MANIFEST.txt`;
the copied license-text hashes are in the repository provenance manifest.
The OpenCV FFmpeg source commit is
`7e0f58e459a06b8a9ae6247923d619d24582fe79`; the binary commit is
`11bef4e1575a7f3c1577e726c1d7845ea02bce45`. The owner confirms the binary hash
match and retention of the corresponding source archive. Qt/PySide wheel build
revisions, downstream patches, and Qt Multimedia FFmpeg configuration remain
unavailable. OpenCV and SciPy license files match installed wheel files.
Ten version-matched source archives are retained locally; checksums are listed
in the owner-provided `SOURCE-SHA256SUMS.csv`.

Corresponding-source archives and attribution materials are retained locally
for review. A public source URL, written source offer, or other recipient-facing
distribution arrangement has not been established. Therefore local retention
must not be represented as public source availability; document and provide an
applicable recipient-facing arrangement, including relevant build revisions
and patches, before public binary distribution.
