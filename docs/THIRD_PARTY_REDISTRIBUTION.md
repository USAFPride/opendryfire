# Third-party dependency and redistribution inventory

Reviewed 2027-01-01 against source checkpoint `e28f6507dd3c21c6afbc4e02710be52fb21d88e5`,
its regenerated lock, and packaging-only checkpoint
`66281d8f4c5d3617cef8012a318a5ea36777a216`. This is an engineering inventory,
not a legal opinion. Recheck actual license files in every release artifact.

## Application and runtime dependencies

| Component in lock | License identified | Redistribution work |
| --- | --- | --- |
| OpenDryFire 0.1.0 | Apache-2.0; `LICENSE` and `NOTICE` | Keep both files with source and any distribution. |
| NumPy 2.5.2 | BSD-3-Clause; wheel may include OpenBLAS (BSD-3-Clause/BSD-3-Clause-Attribution) and libgfortran (GPL-3.0 with GCC Runtime Library Exception) | Retain the notices and texts supplied by the selected wheel. Inventory the actual bundled native libraries. |
| opencv-python 5.1.0.95 (non-Darwin lock marker) | Python wheel project MIT; OpenCV Apache-2.0; FFmpeg LGPL-2.1; other bundled components have separate entries in `LICENSE-3RD-PARTY.txt` | Preserve all applicable wheel notices and license texts. Identify every native DLL/extension in the actual bundle. This version carries FFmpeg 9.0.2; record the exact wheel and binary hashes for each release. |
| opencv-python 5.0.0.93 (Darwin lock marker) | Python wheel project MIT; OpenCV Apache-2.0; FFmpeg LGPL-2.1; other bundled components have separate entries in `LICENSE-3RD-PARTY.txt` | Retained to preserve published wheel support for macOS 13/14. Its FFmpeg 8.1.1 advisory exposure is unresolved and this review does not qualify macOS. |
| SciPy 1.18.0 | Modified BSD-3-Clause, with separately licensed bundled components | Preserve license files supplied with the wheel and inventory native numerical libraries actually collected. |
| sounddevice 0.5.6 | MIT; PortAudio is also MIT | Preserve notices if redistributed. Linux uses an installed PortAudio library; Windows/macOS wheel contents and the final bundle still need inspection. |
| cffi 2.1.1 | MIT | Preserve its license if distributing the package or its files. |
| pycparser 3.0 | BSD-3-Clause | Preserve its license if distributing the package or its files. |
| PyObjC 12.2.2 family (Darwin marker only) | MIT | Preserve applicable notices in macOS distributions. Windows bundles do not include this platform-specific dependency. |
| PySide6-Essentials 6.12.1, PySide6-Addons 6.12.1, shiboken6 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only, or commercial Qt terms; Qt and Qt for Python have additional third-party notices | Select and satisfy one license path. For LGPL distribution, provide required license/source information and preserve the ability to replace/relink the library. Include Qt and Qt for Python notices for components actually shipped. Validate the actual PyInstaller layout and user rights before distribution. |
| Qt Multimedia FFmpeg backend in the installed PySide6 Windows wheels | FFmpeg LGPL-2.1; the installed Qt Multimedia DLL set reports FFmpeg product version 9.0.2 | Preserve FFmpeg attribution/license material for the Qt binaries actually collected, in addition to OpenCV's independent FFmpeg component. |

## Development and build tooling

These are not application runtime dependencies. Their presence in an environment
does not by itself mean their code is shipped in the portable application.

| Component | Version at reviewed lock | License identified | Distribution note |
| --- | --- | --- | --- |
| pytest | 9.1.1 | MIT | Test-only. |
| colorama | 0.4.6 | BSD-3-Clause | Test/CLI transitive dependency. |
| iniconfig | 2.3.0 | MIT | Test-only transitive dependency. |
| packaging | 26.3 | Apache-2.0 | Transitive build/test utility. |
| pluggy | 1.6.0 | MIT | Test-only transitive dependency. |
| Pygments | 2.21.0 | BSD-2-Clause | Test-only transitive dependency. |
| hatchling | Not version-pinned in `pyproject.toml` or `uv.lock` | MIT | Build backend resolved in the PEP 517 build environment; pin or otherwise record it for reproducible source builds. |
| PyInstaller | 6.19.0 in packaging checkpoint | GPL-2.0-or-later with a bootloader exception; selected files Apache-2.0 | PyInstaller states generated bundles may use the application/dependency licenses and do not require PyInstaller notices solely because PyInstaller built them. Do not modify PyInstaller without reviewing its GPL terms. |
| pyinstaller-hooks-contrib | 2026.11 in packaging checkpoint | GPL-2.0-or-later for standard hooks; Apache-2.0 for runtime hooks | Build-time hook package. Review exact hooks and whether any hook/runtime files are copied into a release bundle. |
| altgraph, macholib, pefile, pywin32-ctypes, setuptools | 0.17.5, 1.16.4, 2024.8.26, 0.2.3, 84.2.1 in packaging checkpoint | MIT family | Build-only dependencies in that packaging lock; confirm exact distribution metadata when carrying the group forward. |

## Release artifact checklist

The packaging-only PyInstaller spec at `66281d8f4c5d3617cef8012a318a5ea36777a216`
explicitly collects application plans/data, Qt platform and Multimedia plugins,
and native binaries. It does not explicitly add a third-party license directory.
The packaging README already leaves native-license reconciliation as a release
gate. Before distributing a bundle:

1. Generate the inventory from that exact bundle and map each `.dll`, `.pyd`,
   executable, Qt plugin, and other native library to its source package/version.
2. Include applicable project, Qt, OpenCV, FFmpeg, NumPy/SciPy and other bundled
   third-party license texts/notices. Preserve OpenDryFire's `LICENSE` and
   `NOTICE` attribution.
3. Record the Qt licensing path, Qt source/offer location, relinking procedure,
   any applicable installation information, and ensure no EULA or distribution
   mechanism removes LGPL rights.
4. Review Microsoft runtime and other system redistributions separately.
5. Re-run security scanning on Python packages and inspect embedded native
   components; `pip-audit` does not replace native-binary review.

The validation environment was inspected without building a distribution. The
Windows OpenCV wheel contains `cv2/LICENSE.txt` and
`cv2/LICENSE-3RD-PARTY.txt`; NumPy has a `dist-info/licenses` tree. The PySide6
Essentials/Addons and shiboken6 wheels expose `LicenseRef-Qt-Commercial.txt` in
their `dist-info/licenses` directories. The installed SciPy wheel had no
`dist-info/licenses` directory or top-level license file at the inspected
paths. PyInstaller collection behavior for these files is not inferred from
the development environment; the release bundle must be inventoried directly.

## Security status at review

OpenCV 5.1.0.95 is available for Windows and its wheel project reports FFmpeg
9.0.2. Its maintainer confirmed the reported vulnerabilities in FFmpeg 8.1.1
are fixed in FFmpeg 9; the separate CVE-2026-8461 is fixed in FFmpeg 8.1.2
and therefore also in 9. The lock uses this version on non-Darwin platforms.
Darwin remains at 5.0.0.93 for macOS 13/14 wheel availability, so the OpenCV
FFmpeg 8.1.1 advisories remain unresolved there; macOS is not qualified by this
Windows-only remediation. The current PySide6 pin remains 6.12.1. Qt's
CVE-2026-124632 font information disclosure and CVE-2026-124650 font-loading
stack overflow both affect 6.12.1; the listed 6.12.2 fix was not published at
this review date. The project owner has accepted these two findings as
temporary residual risks under the exposure assumptions and mitigations in
[`RELEASE_SECURITY_NOTICE.md`](RELEASE_SECURITY_NOTICE.md). They are not
absolute blockers while that notice and mitigation ship with a release.
Recheck and update to a verified compatible fixed PySide release as soon as
available. This acceptance does not waive native-component scanning, other
security findings, or redistribution compliance.
The synchronized Windows wheels expose OpenCV's prebuilt FFmpeg component and
Qt Multimedia FFmpeg DLLs; Qt's `avcodec`, `avformat`, `avutil`, and
`swresample` version resources identify FFmpeg 9.0.2 in the installed Qt
wheel. No distribution binary inventory was generated. Raspberry Pi and Linux
ARM64 qualification are deferred; this change removes the Linux ARM64 CI
qualification job and makes no compatibility claim for that platform.

References: [OpenCV wheel license and component notes](https://pypi.org/project/opencv-python/5.1.0.95/),
[OpenCV FFmpeg 8.1.1 vulnerability report](https://github.com/opencv/opencv-python/issues/1272),
[OpenCV FFmpeg CVE-2026-8461 report](https://github.com/opencv/opencv-python/issues/1248),
[Qt CVE-2026-124632 advisory](https://www.qt.io/blog/security-advisory-cve-2026-124632-qt),
[Qt CVE-2026-124650 advisory](https://www.qt.io/blog/security-advisory-cve-2026-124650-qt),
[Qt 6.12 release plan](https://wiki.qt.io/Qt_6.12_Release),
[NumPy license and vendored components](https://numpy.org/doc/stable/license.html),
[SciPy licensing](https://docs.scipy.org/doc/scipy/tutorial/core-dev/index.html#licensing),
[PySide6 license expression](https://pypi.org/project/PySide6-Essentials/6.12.1/),
[Qt LGPL obligations](https://www.qt.io/development/open-source-lgpl-obligations),
[PyInstaller license](https://www.pyinstaller.org/en/stable/license.html).
