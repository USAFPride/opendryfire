# Windows x64 release gates

This checklist consolidates documented software, licensing, security, and
operator gates. It is not a release approval. Raspberry Pi/Linux ARM64
qualification is deferred; physical acceptance is separate.

## Application and platform

- [x] Windows x64 source workflow documented: Windows 10/11, Python 3.12+,
  `uv`, and camera/microphone permissions for live use.
- [x] General installation, safety boundaries, user profile behavior, and
  troubleshooting pointers documented in the README.
- [ ] Verify packaged startup and shutdown on clean Windows 10 and Windows 11
  systems without development Python, source, PATH, or Qt installations.
- [ ] Complete operator physical acceptance. Reported concerns include
  occasional missed laser events, inconsistent physical classification, and
  oversized overlay after re-locking. The last symptom has not been reproduced.

## Licensing and corresponding source

- [x] OpenDryFire Apache-2.0 `LICENSE` and `NOTICE` retained.
- [x] Copied Qt LGPLv3, PySide LGPLv3, OpenCV wheel, OpenCV third-party, and
  SciPy license texts and provenance hashes recorded in
  `packaging/licenses/PROVENANCE-MANIFEST.txt`.
- [x] Qt Virtual Keyboard disposition documented: Qt 6.12 lists commercial or
  GPLv3 licensing, not LGPLv3. The reviewed artifact includes its DLL and
  platform input-context plugin. Application source has no direct use, but
  packaging exclusion is not yet demonstrated.
- [ ] Either exclude Virtual Keyboard's library, plugin, QML/resource files,
  and associated dependencies, with package-content checks and GUI validation,
  or establish a valid commercial/GPLv3 distribution basis.
- [ ] Map every binary in the final native inventory to exact component,
  applicable license, copyright notices, and corresponding source. Add missing
  full texts/notices for Qt/PySide, FFmpeg, OpenCV, Python, numerical/audio
  libraries, and runtime components as applicable to that inventory.
- [ ] Establish exact wheel/DLL source revisions, patches, and FFmpeg build
  configuration. Matching version labels or source archive hashes alone do
  not prove binary correspondence.
- [ ] Provide corresponding source or a compliant source offer under
  distributor control, including any distributor patches.
- [ ] Document LGPL replacement/relinking rights and test replacement plus
  relaunch against a copy of the final portable bundle. Provide installation
  information where required by the LGPL and the distribution circumstances.

## Security

- [x] The project owner's temporary acceptance of Qt 6.12.1 CVE-2026-124632
  and CVE-2026-124650 is preserved in `RELEASE_SECURITY_NOTICE.md`; it remains
  conditional and must be updated when a verified compatible fix is available.
- [ ] Resolve the unaccepted FFmpeg findings for the exact bundled build.
  FFmpeg 9.0.2 libraries are present; feature configuration and patch
  correspondence are unresolved. Do not claim remediation from a version
  number alone.
- [ ] Reconcile all native binaries with security findings and scan the exact
  artifact before distribution.

## Artifact and operator checks

- [ ] Build only into a new output directory after licensing basis and clean
  source provenance are reviewed. Do not reuse the previously reviewed bundle.
- [ ] Generate fresh release metadata, native inventory, and SHA-256 manifest.
- [ ] Verify license materials are actually present in the artifact and test
  CLI/GUI startup under a disposable profile.
- [ ] Keep physical target alignment, camera/audio behavior, and user-reported
  scoring concerns distinct from synthetic software regression results.

No gate above implies distribution approval. Do not publish until blockers are
resolved and the project owner approves the release.
