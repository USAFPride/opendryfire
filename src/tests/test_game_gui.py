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

@pytest.mark.skip(reason='Game editor removed')
def test_game_editor_and_generic_results(window):
    main,root=window
    main.navigate('game_library')
    main.game_editor.refresh_artworks()
    editor=main.game_editor
    assert editor.artwork_selector.currentText()=='Neutral'
    editor.print_width.setText('6 in')
    assert editor.print_height.text().endswith('mm')
    editor.add_entry()
    item=editor.objectives.topLevelItem(0).child(0)
    editor.objectives.itemWidget(item,2).setValue(9)
    editor.stage_rule.setCurrentText('Ordered')
    editor.duration.setValue(2); editor.repeat_delay.setValue(1)
    editor.retain_markers.setChecked(True)
    with patch('opendryfire.game_editor.QInputDialog.getText',return_value=('Arcade',True)):
        editor.new_button.click()
    assert game_config.load_game('Arcade').objectives[0].points==9
    assert main.generic_game.currentText()=='Arcade'
    main.generic_start.click(); main.add_generic_event(); main.generic_stop.click()
    assert main.generic_results.count()==1
    record=generic_session.load_record(main.generic_results.item(0).data(Qt.ItemDataRole.UserRole))
    assert record.event_count==1 and len(record.rounds)==1
    assert not hasattr(main, 'generic_event')
    main.navigate('results'); main.generic_results.setCurrentRow(0)
    assert '1 events' in main.generic_result_detail.text()
    assert main.generic_rounds.rowCount()==1
    assert main.generic_rounds.item(0,2).text()=='1'
    csv=root/'result.csv'
    with patch('opendryfire.gui.QFileDialog.getSaveFileName',return_value=(str(csv),'')):
        main.generic_result_export.click()
    assert 'Arcade' in csv.read_text()
    with patch('opendryfire.gui.QMessageBox.question',return_value=QMessageBox.StandardButton.No):
        main.generic_result_delete.click()
    assert main.generic_results.count()==1
    with patch('opendryfire.gui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
        main.generic_result_delete.click()
    assert main.generic_results.count()==0
    assert main._worker is None






@pytest.mark.skip(reason='Game editor removed')
def test_objective_drag_preserves_area_defaults_and_overrides(window):
    main,_=window
    main.navigate('game_library')
    editor=main.game_editor
    tree=editor.objectives
    stage=tree.topLevelItem(0)
    for key in ('area-1','area-2','area-3'):
        editor.area_selector.setCurrentIndex(editor.area_selector.findData(key))
        tree.setCurrentItem(stage)
        editor.add_entry()
    assert stage.childCount()==3
    tree.itemWidget(stage.child(1),2).setValue(47)
    tree.itemWidget(stage.child(2),2).setValue(21)
    tree.itemWidget(stage.child(2),2).setValue(20)
    source=tree.visualItemRect(stage.child(0)).center()
    source.setX(tree.columnViewportPosition(0)+40)
    destination=tree.visualItemRect(stage.child(2)).bottomLeft()
    destination.setX(source.x()); destination.setY(destination.y()+4)
    QTest.mouseClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=source)
    mime=tree.model().mimeData([tree.model().index(0,0,tree.model().index(0,0))])
    enter=QDragEnterEvent(source,Qt.DropAction.MoveAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    move=QDragMoveEvent(destination,Qt.DropAction.MoveAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    drop=QDropEvent(QPointF(destination),Qt.DropAction.MoveAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    for event in (enter,move,drop): QApplication.sendEvent(tree.viewport(),event)
    QApplication.processEvents()
    assert [stage.child(i).data(1,Qt.ItemDataRole.UserRole.value+2) for i in range(3)]==['area-2','area-3','area-1']
    entries=editor._collect('Ordered').stages[0].entries
    assert [(e.area_id,e.points) for e in entries]==[('area-2',47),('area-3',20),('area-1',None)]
    with patch('opendryfire.game_editor.QInputDialog.getText',return_value=('Ordered',True)):
        editor.create_game()
    saved=game_config.load_game('Ordered')
    assert saved.stages[0].entries==entries
    with patch('opendryfire.game_editor.QInputDialog.getText',return_value=('Copy',True)):
        editor.duplicate_game()
    copy=game_config.load_game('Copy')
    assert [(e.area_id,e.points) for e in copy.stages[0].entries]==[(e.area_id,e.points) for e in entries]
    assert {e.id for e in copy.stages[0].entries}.isdisjoint({e.id for e in entries})
    editor.load_selected('Ordered')
    assert editor._collect('Ordered').stages==saved.stages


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


@pytest.mark.skip(reason='Game editor removed')
def test_stage_and_entry_gui_controls_and_cross_stage_drop(window):
    main,_=window
    main.navigate('game_library')
    editor=main.game_editor; tree=editor.objectives
    first=tree.topLevelItem(0)
    editor.area_selector.setCurrentIndex(editor.area_selector.findData('area-1'))
    tree.setCurrentItem(first); editor.add_entry_button.click()
    first_entry=first.child(0); first_id=first_entry.data(0,Qt.ItemDataRole.UserRole)
    tree.itemWidget(first_entry,2).setValue(44)
    editor.duplicate_entry_button.click()
    assert first.childCount()==2 and first.child(1).data(0,Qt.ItemDataRole.UserRole)!=first_id
    assert first.child(1).data(2,Qt.ItemDataRole.UserRole.value+4)==44
    editor.move_up_button.click()
    assert first.child(0).data(0,Qt.ItemDataRole.UserRole)!=first_id
    editor.move_down_button.click()
    assert first.child(1).data(0,Qt.ItemDataRole.UserRole)!=first_id
    editor.remove_entry_button.click()
    assert first.childCount()==1
    tree.setCurrentItem(first); editor.add_stage_button.click()
    second=tree.topLevelItem(1)
    with patch('opendryfire.game_editor.QInputDialog.getText',return_value=('Second',True)):
        editor.rename_stage_button.click()
    assert second.text(0)=='Second'
    editor.area_selector.setCurrentIndex(editor.area_selector.findData('area-2'))
    editor.add_entry_button.click()
    assert second.childCount()==1
    tree.setCurrentItem(second)
    editor.stage_rule.setCurrentText('Any N')
    editor.any_n.setValue(1)
    _drop_tree_item(tree,first.child(0),second)
    assert first.childCount()==0 and second.childCount()==2
    moved=second.child(1)
    assert moved.data(2,Qt.ItemDataRole.UserRole.value+4)==44
    moved_id=moved.data(0,Qt.ItemDataRole.UserRole)
    _drop_tree_item(tree,second,first,after=False)
    assert tree.topLevelItem(0) is second
    assert tree.topLevelItem(0).child(1).data(0,Qt.ItemDataRole.UserRole)==moved_id
    tree.setCurrentItem(second); editor.duplicate_stage_button.click()
    assert tree.topLevelItemCount()==3
    duplicate=tree.topLevelItem(1)
    assert duplicate.data(0,Qt.ItemDataRole.UserRole)!=second.data(0,Qt.ItemDataRole.UserRole)
    assert duplicate.childCount()==2
    assert tree.dragEnabled() and tree.acceptDrops()
    with patch('opendryfire.gui.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes), \
         patch('opendryfire.game_editor.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
        editor.delete_stage_button.click()
    assert tree.topLevelItemCount()==2
    with patch('opendryfire.game_editor.QInputDialog.getText',return_value=('Stages',True)):
        editor.create_game()
    saved=game_config.load_game('Stages')
    assert saved.stages[0].name=='Second' and saved.stages[0].rule=='Any N'
    assert saved.stages[0].entries[1].id==moved_id
    editor.load_selected('Stages')
    assert editor._collect('Stages').stages==saved.stages
    assert tree.dragEnabled() and tree.acceptDrops()
    _drop_tree_item(tree,tree.topLevelItem(0),tree.topLevelItem(1),after=True)
    assert tree.topLevelItem(1).data(0,Qt.ItemDataRole.UserRole)==saved.stages[0].id


@pytest.mark.skip(reason='Game editor removed')
def test_move_controls_cross_stage_boundary(window):
    main,_=window
    main.navigate('game_library')
    editor=main.game_editor;tree=editor.objectives
    first=tree.topLevelItem(0)
    editor.add_entry_button.click()
    entry=first.child(0); identifier=entry.data(0,Qt.ItemDataRole.UserRole)
    editor.add_stage_button.click();second=tree.topLevelItem(1)
    tree.setCurrentItem(entry);editor.move_down_button.click()
    assert first.childCount()==0 and second.child(0).data(0,Qt.ItemDataRole.UserRole)==identifier
    editor.move_up_button.click()
    assert first.child(0).data(0,Qt.ItemDataRole.UserRole)==identifier and second.childCount()==0


def _tree_snapshot(tree):
    return tuple((stage.data(0,Qt.ItemDataRole.UserRole),tuple(
        (stage.child(j).data(0,Qt.ItemDataRole.UserRole),
         stage.child(j).data(1,Qt.ItemDataRole.UserRole.value+2),
         stage.child(j).data(2,Qt.ItemDataRole.UserRole.value+4))
        for j in range(stage.childCount())))
        for stage in (tree.topLevelItem(i) for i in range(tree.topLevelItemCount())))


@pytest.mark.skip(reason='Game editor removed')
def test_native_drag_lifecycle_moves_once_and_rejections_preserve_tree(window):
    main,_=window;main.navigate('game_library');editor=main.game_editor;tree=editor.objectives
    first=tree.topLevelItem(0)
    for key in ('area-1','area-2'):
        editor.area_selector.setCurrentIndex(editor.area_selector.findData(key))
        tree.setCurrentItem(first);editor.add_entry()
    tree.itemWidget(first.child(1),2).setValue(41)
    editor.add_stage();second=tree.topLevelItem(1)
    before=_tree_snapshot(tree)
    source=first.child(0)
    pos=tree.visualItemRect(source).center();pos.setX(tree.columnViewportPosition(0)+40)
    QTest.mouseClick(tree.viewport(),Qt.MouseButton.LeftButton,pos=pos)
    class FakeDrag:
        def __init__(self,owner):self.owner=owner
        def setMimeData(self,mime):self.mime=mime
        def exec(self,action):
            target=tree.visualItemRect(second).center()
            drop=QDropEvent(QPointF(target),Qt.DropAction.MoveAction,self.mime,
                            Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
            tree.dropEvent(drop)
            assert drop.isAccepted()
            return action
    with patch('opendryfire.game_editor.QDrag',FakeDrag):
        tree.startDrag(Qt.DropAction.MoveAction)
    after=_tree_snapshot(tree)
    assert sum(len(entries) for _,entries in before)==sum(len(entries) for _,entries in after)==2
    assert {entry for _,entries in before for entry in entries}=={entry for _,entries in after for entry in entries}
    assert first.childCount()==1
    assert second.childCount()==1 and second.child(0).parent() is second
    class CancelDrag(FakeDrag):
        def exec(self,action):return Qt.DropAction.IgnoreAction
    unchanged=_tree_snapshot(tree)
    with patch('opendryfire.game_editor.QDrag',CancelDrag):tree.startDrag(Qt.DropAction.MoveAction)
    assert _tree_snapshot(tree)==unchanged
    tree.setCurrentItem(first)
    invalid=QDropEvent(QPointF(tree.visualItemRect(first.child(0)).center()),
        Qt.DropAction.MoveAction,tree.model().mimeData([tree.indexFromItem(first,0)]),
        Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    tree.dropEvent(invalid)
    assert not invalid.isAccepted() and _tree_snapshot(tree)==unchanged


@pytest.mark.skip(reason='Game editor removed')
def test_cross_stage_drag_keeps_source_when_selection_changes(window):
    main,_=window;main.navigate('game_library');editor=main.game_editor;tree=editor.objectives
    first=tree.topLevelItem(0)
    editor.add_entry();entry=first.child(0)
    tree.itemWidget(entry,2).setValue(53)
    editor.add_stage();second=tree.topLevelItem(1)
    before=_tree_snapshot(tree)
    tree.setCurrentItem(entry)
    class CrossingDrag:
        def __init__(self,owner):pass
        def setMimeData(self,mime):self.mime=mime
        def exec(self,action):
            # A platform drag can change the current row while crossing a
            # stage boundary. The drag source must remain the original entry.
            tree.setCurrentItem(second)
            target=tree.visualItemRect(second).bottomLeft()
            target.setX(tree.columnViewportPosition(0)+40)
            target.setY(target.y()+4)
            assert tree.itemAt(target) is None
            event=QDropEvent(QPointF(target),Qt.DropAction.MoveAction,self.mime,
                             Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
            tree.dropEvent(event)
            assert event.isAccepted()
            return action
    with patch('opendryfire.game_editor.QDrag',CrossingDrag):
        tree.startDrag(Qt.DropAction.MoveAction)
    assert first.childCount()==0 and second.childCount()==1
    assert _tree_snapshot(tree)[1][1][0]==before[0][1][0]
    assert editor._collect('Crossing').stages[1].entries[0].points==53


@pytest.mark.parametrize('size',[(1200,850),(1920,1080)])
@pytest.mark.skip(reason='Game editor removed')
def test_add_entry_controls_stay_adjacent(window,size):
    main,_=window;main.resize(*size);main.navigate('game_library')
    QApplication.processEvents()
    editor=main.game_editor
    label=next(child for child in editor.findChildren(QLabel) if child.text()=='Area to add')
    controls=[label,editor.area_selector,editor.add_entry_button]
    rectangles=[widget.mapToGlobal(widget.rect().topLeft()) for widget in controls]
    assert rectangles[1].x()-(rectangles[0].x()+label.width())<25
    assert rectangles[2].x()-(rectangles[1].x()+editor.area_selector.width())<25
    assert max(point.y()+widget.height()//2 for point,widget in zip(rectangles,controls))-min(
        point.y()+widget.height()//2 for point,widget in zip(rectangles,controls))<=2


@pytest.mark.skip(reason='Game editor removed')
def test_delete_final_stage_keeps_empty_edit_state_and_blocks_save(window):
    main,_=window;main.navigate('game_library');editor=main.game_editor;tree=editor.objectives
    with patch('opendryfire.game_editor.QInputDialog.getText',return_value=('EmptyCheck',True)):
        editor.create_game()
    assert tree.topLevelItemCount()==1
    tree.setCurrentItem(tree.topLevelItem(0))
    with patch('opendryfire.game_editor.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes):
        editor.delete_stage()
    assert tree.topLevelItemCount()==0
    assert 'Add Stage' in editor.status.text()
    assert 'Add Stage' in editor.rule_help.text()
    with patch('opendryfire.game_editor.QMessageBox.warning') as warning:
        editor.save_game()
    warning.assert_called_once()
    assert tree.topLevelItemCount()==0
    assert len(game_config.load_game('EmptyCheck').stages)==1
    editor.add_stage_button.click()
    assert tree.topLevelItemCount()==1
