"""Optional PySide6-Essentials desktop shell with placeholder navigation."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QListWidget,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


PAGES = (
    ("Camera preview", "Camera preview is not implemented yet."),
    ("Device settings", "Device settings are not implemented yet."),
    ("Preferences", "Preferences are not implemented yet."),
    ("Diagnostics", "Diagnostics are not implemented yet."),
)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OpenDryFire")
        self.resize(900, 600)
        root = QWidget(self)
        layout = QVBoxLayout(root)
        self.navigation = QListWidget(root)
        self.pages = QStackedWidget(root)
        for title, description in PAGES:
            self.navigation.addItem(title)
            page = QWidget(self.pages)
            page_layout = QVBoxLayout(page)
            label = QLabel(description, page)
            label.setObjectName("pageDescription")
            page_layout.addWidget(label)
            self.pages.addWidget(page)
        self.navigation.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.navigation.setCurrentRow(0)
        layout.addWidget(self.navigation)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(root)


def main(argv: list[str] | None = None) -> int:
    """Create the Qt application, show the shell, and return its exit status."""
    app = QApplication.instance() or QApplication(argv or sys.argv)
    window = MainWindow()
    window.show()
    # Keep a Python reference until the event loop exits; Qt then owns normal
    # close-event and top-level window teardown behavior.
    app._opendryfire_window = window
    return app.exec()
