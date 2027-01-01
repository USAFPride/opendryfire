# Windows release security notice: Qt font advisories

**Applies to:** Windows x64 builds using PySide6/Qt 6.12.1.

**Status:** Temporary residual risk accepted by the project owner. This notice
does not certify physical acceptance or waive any other release requirement.

## Findings

Qt lists both issues as affecting Qt 6.12.1 and lists Qt 6.12.2 as fixed:

| CVE | Upstream rating | Effect and trigger |
| --- | --- | --- |
| CVE-2026-124632 | CVSS 4.0: 0.2, Low | Rendering certain specially crafted bitmap fonts through Qt's FreeType font engine may disclose unintended memory contents. |
| CVE-2026-124650 | CVSS 4.0: 4.0, Medium | Loading a specially crafted color font through Qt `FontLoader` or `QFontDatabase` can cause excessive recursion and a stack overflow (application denial of service). |

The affected Qt range for both includes 6.12.1; Qt lists 6.12.2 as the fix.
At this review, Qt's plan had 6.12.2 targeted for January 14, 2027, and
compatible PySide6 6.12.2 wheels were not available. Sources: [CVE-2026-124632
advisory](https://www.qt.io/blog/security-advisory-cve-2026-124632-qt),
[CVE-2026-124650 advisory](https://www.qt.io/blog/security-advisory-cve-2026-124650-qt),
[Qt 6.12 release plan](https://wiki.qt.io/Qt_6.12_Release).

## Application exposure review

Read-only source inspection found no application calls to `QFontDatabase`,
`addApplicationFont`, or Qt QML `FontLoader`, and no bundled TTF, OTF, or TTC
font files. The GUI uses normal Qt widgets and displays application and user
text with the platform's selected system font. It has no feature for importing
or previewing font files. This narrows exposure to Qt's normal system-font
rendering paths and removes the direct application-triggered font-loading
paths named by the stack-overflow advisory. It does not make exposure zero:
Qt still renders text, and a specially crafted font installed or made
available to Windows may reach Qt's font engine.

These findings concern confidentiality disclosure and application
availability. The reviewed advisory descriptions do not identify an
application-level path for changing OpenDryFire scoring, geometry, calibration,
or persisted session data. That is an exposure assessment, not a claim that
the Qt defects are harmless.

## User mitigation

- Install and use OpenDryFire only with fonts from sources you trust.
- Do not install, preview, or otherwise make untrusted bitmap or color font
  files available while using the application.
- Keep Windows and its security updates current.
- Install the corrected OpenDryFire release once it updates to a verified
  compatible fixed Qt/PySide build.

## Planned update

When PySide6-Essentials, PySide6-Addons, and shiboken publish a compatible
security-fixed release, update all aligned Qt for Python pins, regenerate and
check `uv.lock`, rerun the Windows GUI and full regression suites, repeat the
Python and native-component security review, and replace this notice with the
verified fixed versions and release date. Do not carry this risk acceptance
forward after the fixed build is available and validated.

The project owner accepts this temporary risk for the stated Windows x64
release scope. The acceptance does not authorize distribution unless the
separate license and native-binary requirements in
[`THIRD_PARTY_REDISTRIBUTION.md`](THIRD_PARTY_REDISTRIBUTION.md) are satisfied.
