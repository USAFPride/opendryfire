"""Standalone launcher for the production artwork editor widget."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from opendryfire.artwork_editor import ArtworkEditor, ArtworkView, make_neutral_sample

EditorWindow = ArtworkEditor  # compatibility for standalone GUI checks


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = ArtworkEditor()
    window.setWindowTitle("Generic Artwork Editor Prototype")
    window.resize(1200, 850)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
