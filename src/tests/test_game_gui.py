import os
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
pytest.importorskip('PySide6')
from PySide6.QtGui import QImage, QDropEvent, QDragEnterEvent, QDragMoveEvent
from PySide6.QtCore import Qt, QTimer, QEvent, QPointF
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
from PySide6.QtTest import QTest
from opendryfire import artwork, game_config, generic_session, gui, devices
from opendryfire.artwork_geometry import ArtworkElement
from opendryfire.gui import MainWindow

@pytest.fixture
def window(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(devices,'list_devices',lambda:[])
    monkeypatch.setattr(gui,'gui_prefs_path',lambda:tmp_path/'gui.json')
    monkeypatch.setattr(gui,'sessions_dir',lambda:tmp_path/'training-sessions')
    monkeypatch.setattr(artwork,'presets_dir',lambda root=None:tmp_path/'artwork-presets')
    monkeypatch.setattr(game_config,'games_dir',lambda root=None:tmp_path/'games')
    monkeypatch.setattr(generic_session,'records_dir',lambda root=None:tmp_path/'generic-sessions')
    image=tmp_path/'neutral.png'
    pixels=QImage(600,400,QImage.Format.Format_RGB32); pixels.fill(0xffffffff); assert pixels.save(str(image))
    preset=artwork.ArtworkPreset('Neutral',str(image.resolve()),artwork.validate_source(image,600,400),(600,400),True,
        geometry=(ArtworkElement('area-1','rect',((10,10),(100,100)),area_name='Area 1',default_arcade_points=5),
                  ArtworkElement('area-2','circle',((200,200),(240,200)),area_name='Area 2',default_arcade_points=12),
                  ArtworkElement('area-3','poly',((300,40),(450,40),(400,180)),area_name='Area 3',default_arcade_points=20)))
    artwork.save_preset(preset)
    main=MainWindow(); main.resize(1200,850); main.show(); app.processEvents()
    yield main,tmp_path
    main.close(); app.processEvents()









def _drop_tree_item(tree, source, target, *, after=False):
    source_pos=tree.visualItemRect(source).center()
    source_pos.setX(tree.columnViewportPosition(0)+40)
    target_pos=tree.visualItemRect(target).center()
    target_pos.setX(source_pos.x())
    if after: target_pos.setY(tree.visualItemRect(target).bottom()-2)
    QTest.mouseClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=source_pos)
    mime=tree.model().mimeData([tree.indexFromItem(source,0)])
    events=(QDragEnterEvent(source_pos,Qt.DropAction.MoveAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier),
            QDragMoveEvent(target_pos,Qt.DropAction.MoveAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier),
            QDropEvent(QPointF(target_pos),Qt.DropAction.MoveAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
    for event in events: QApplication.sendEvent(tree.viewport(),event)
    QApplication.processEvents()
    assert events[-1].isAccepted()
    assert tree.dragEnabled() and tree.acceptDrops() and tree.viewport().acceptDrops()






def _tree_snapshot(tree):
    return tuple((stage.data(0,Qt.ItemDataRole.UserRole),tuple(
        (stage.child(j).data(0,Qt.ItemDataRole.UserRole),
         stage.child(j).data(1,Qt.ItemDataRole.UserRole.value+2),
         stage.child(j).data(2,Qt.ItemDataRole.UserRole.value+4))
        for j in range(stage.childCount())))
        for stage in (tree.topLevelItem(i) for i in range(tree.topLevelItemCount())))
