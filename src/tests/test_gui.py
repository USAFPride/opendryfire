import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel

from opendryfire.gui import MainWindow, PAGES


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_main_window_has_placeholder_navigation_and_switches_pages(app):
    window = MainWindow()
    assert window.navigation.count() == len(PAGES) == 4
    assert [window.navigation.item(i).text() for i in range(4)] == [p[0] for p in PAGES]
    window.navigation.setCurrentRow(2)
    assert window.pages.currentIndex() == 2
    label = window.pages.currentWidget().findChild(QLabel, "pageDescription")
    assert label.text() == PAGES[2][1]
    window.close()
