"""Reusable stage-based editor for camera-independent arcade configurations."""
from __future__ import annotations
from dataclasses import replace
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QBrush, QDrag
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,QLabel,QComboBox,
    QPushButton,QLineEdit,QCheckBox,QDoubleSpinBox,QTreeWidget,QTreeWidgetItem,QSpinBox,
    QInputDialog,QMessageBox,QHeaderView)
from . import artwork,game_config

ID=Qt.ItemDataRole.UserRole.value
KIND=ID+1
AREA=ID+2
DEFAULT=ID+3
OVERRIDE=ID+4
RULE=ID+5
ANY_N=ID+6
INHERIT=-10001
RULE_HELP={
    'Any One':'Any One: one configured entry; matching behavior is pending.',
    'All':'All: every configured entry; matching behavior is pending.',
    'Any N':'Any N: the specified number of entries; matching behavior is pending.',
    'Ordered':'Ordered: entries appear in sequence; matching behavior is pending.',
}

class StageTree(QTreeWidget):
    reordered=Signal()
    def startDrag(self, supported_actions):
        # QAbstractItemView's default startDrag removes source rows after a
        # MoveAction. dropEvent below already transfers the original item.
        # Running QDrag directly keeps that second removal from losing it.
        if len(self.selectedItems())!=1:
            return
        self._drag_item=self.selectedItems()[0]
        drag=QDrag(self)
        self._drag_mime=self.model().mimeData(self.selectedIndexes())
        drag.setMimeData(self._drag_mime)
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._drag_item=None
            self._drag_mime=None
    def _source_item(self):
        if getattr(self,'_drag_item',None) is not None:
            return self._drag_item
        selected=self.selectedItems()
        return selected[0] if len(selected)==1 else None
    def _target_item(self,point,source):
        target=self.itemAt(point)
        if target is not None or source.data(0,KIND)=='stage':
            return target
        # Empty viewport space below a stage header belongs to that stage.
        # In particular, a physical drop between a header and its first entry
        # must not silently append the dragged entry to its original stage.
        for index in range(self.topLevelItemCount()-1,-1,-1):
            stage=self.topLevelItem(index)
            if point.y()>=self.visualItemRect(stage).top():
                return stage
        return self.topLevelItem(0) if self.topLevelItemCount() else None
    def _allowed(self,event):
        format_name='application/x-qabstractitemmodeldatalist'
        if getattr(self,'_drag_item',None) is not None:
            return (event.source() in (None,self) and
                    event.mimeData().data(format_name)==self._drag_mime.data(format_name))
        if event.source() is self:
            return True
        selected=self.selectedItems()
        if event.source() is not None or len(selected)!=1:
            return False
        if not event.mimeData().hasFormat(format_name):
            return False
        payload=event.mimeData().data(format_name)
        return any(payload==self.model().mimeData(indexes).data(format_name)
                   for indexes in ([self.indexFromItem(selected[0],0)],
                                   self.selectedIndexes()))
    def dragEnterEvent(self,event):
        event.acceptProposedAction() if self._allowed(event) else event.ignore()
    def dragMoveEvent(self,event):
        source=self._source_item()
        target=self._target_item(event.position().toPoint(),source) if source else None
        invalid=(source is None or source is target or
                 source.data(0,KIND)=='stage' and target is not None and target.parent() is not None)
        event.acceptProposedAction() if self._allowed(event) and not invalid else event.ignore()
    def dropEvent(self,event):
        source=self._source_item()
        if not self._allowed(event) or source is None:
            event.ignore(); return
        target=self._target_item(event.position().toPoint(),source)
        if source is target or source.data(0,KIND)=='stage' and target is not None and target.parent() is not None:
            event.ignore(); return
        if source.data(0,KIND)=='stage':
            old=self.indexOfTopLevelItem(source)
            destination=self.topLevelItemCount() if target is None else self.indexOfTopLevelItem(target)
            if target is not None and event.position().y()>self.visualItemRect(target).center().y(): destination+=1
            moved=self.takeTopLevelItem(old)
            if old<destination: destination-=1
            self.insertTopLevelItem(destination,moved)
        else:
            parent=source.parent()
            if target is None:
                destination_parent=parent; destination=parent.childCount()
            elif target.data(0,KIND)=='stage':
                destination_parent=target; destination=target.childCount()
            else:
                destination_parent=target.parent(); destination=destination_parent.indexOfChild(target)
                if event.position().y()>self.visualItemRect(target).center().y(): destination+=1
            old=parent.indexOfChild(source)
            moved=parent.takeChild(old)
            if parent is destination_parent and old<destination: destination-=1
            destination_parent.insertChild(destination,moved)
            destination_parent.setExpanded(True)
        self.setCurrentItem(moved)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept(); self.reordered.emit()

class GameEditor(QWidget):
    games_changed=Signal()
    def __init__(self,parent=None,*,game_root: Path|None=None,artwork_root: Path|None=None):
        super().__init__(parent)
        self.game_root,self.artwork_root=game_root,artwork_root
        self.current: game_config.GameConfig|None=None
        layout=QVBoxLayout(self)
        bar=QHBoxLayout()
        self.selector=QComboBox(self); self.selector.setObjectName('gameSelector')
        self.new_button=QPushButton('New',self); self.save_button=QPushButton('Save',self)
        self.duplicate_button=QPushButton('Duplicate',self); self.delete_button=QPushButton('Delete',self)
        for control in (QLabel('Game',self),self.selector,self.new_button,self.save_button,self.duplicate_button,self.delete_button): bar.addWidget(control)
        layout.addLayout(bar)
        form=QFormLayout()
        self.artwork_selector=QComboBox(self); self.artwork_selector.setObjectName('gameArtworkSelector')
        self.print_width=QLineEdit(self); self.print_width.setPlaceholderText('Optional, e.g. 6 in')
        self.print_height=QLineEdit(self); self.print_height.setReadOnly(True)
        self.overlap=QComboBox(self); self.overlap.addItems(game_config.POLICIES)
        self.duration=QDoubleSpinBox(self); self.duration.setRange(0,86400); self.duration.setSuffix(' s (0 = no limit)')
        self.repeat_delay=QDoubleSpinBox(self); self.repeat_delay.setRange(0,3600); self.repeat_delay.setSuffix(' s')
        self.retain_markers=QCheckBox('Retain markers between rounds',self)
        for title,control in (('Artwork',self.artwork_selector),('Printed width',self.print_width),('Printed height',self.print_height),('Overlap resolution',self.overlap),('Round duration',self.duration),('Repeat delay',self.repeat_delay),('Markers',self.retain_markers)):
            form.addRow(title,control)
        layout.addLayout(form)
        rules=QHBoxLayout()
        self.stage_rule=QComboBox(self); self.stage_rule.addItems(game_config.STAGE_RULES)
        for index, rule in enumerate(game_config.STAGE_RULES):
            self.stage_rule.setItemData(index, RULE_HELP[rule], Qt.ItemDataRole.ToolTipRole)
        self.stage_rule.setToolTip('Stages configure objectives; rounds are session records.')
        self.any_n=QSpinBox(self); self.any_n.setRange(1,1000); self.any_n.setPrefix('N = ')
        self.area_selector=QComboBox(self); self.area_selector.setObjectName('stageAreaSelector')
        self.add_entry_button=QPushButton('Add Entry',self)
        area_controls=QHBoxLayout()
        area_controls.setContentsMargins(0,0,0,0)
        for control in (QLabel('Area to add',self),self.area_selector,self.add_entry_button):
            area_controls.addWidget(control)
        for control in (QLabel('Selected stage rule',self),self.stage_rule,self.any_n): rules.addWidget(control)
        rules.addLayout(area_controls)
        rules.addStretch(1)
        layout.addLayout(rules)
        self.rule_help=QLabel('Stages configure objectives; rounds record timed sessions.',self)
        self.rule_help.setWordWrap(True)
        layout.addWidget(self.rule_help)
        actions=QHBoxLayout()
        self.add_stage_button=QPushButton('Add Stage',self); self.rename_stage_button=QPushButton('Rename Stage',self)
        self.duplicate_stage_button=QPushButton('Duplicate Stage',self); self.delete_stage_button=QPushButton('Delete Stage',self)
        self.duplicate_entry_button=QPushButton('Duplicate Entry',self)
        self.remove_entry_button=QPushButton('Remove Entry',self)
        self.move_up_button=QPushButton('Move Up',self); self.move_down_button=QPushButton('Move Down',self)
        for control in (self.add_stage_button,self.rename_stage_button,self.duplicate_stage_button,
                        self.delete_stage_button,self.duplicate_entry_button,
                        self.remove_entry_button,self.move_up_button,self.move_down_button): actions.addWidget(control)
        layout.addLayout(actions)
        self.objectives=StageTree(self); self.objectives.setObjectName('gameObjectives')
        self.objectives.setHeaderLabels(('Stage / entry','Rule / artwork area','Points'))
        self.objectives.setColumnWidth(0, 210)
        self.objectives.setColumnWidth(1, 230)
        self.objectives.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.objectives.setDragDropMode(QTreeWidget.DragDropMode.InternalMove)
        self.objectives.setDragEnabled(True); self.objectives.setAcceptDrops(True)
        self.objectives.viewport().setAcceptDrops(True)
        self.objectives.setDropIndicatorShown(True)
        self.objectives.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.objectives.reordered.connect(self._restore_point_widgets)
        layout.addWidget(self.objectives,1)
        self.status=QLabel('Create or select a game configuration.',self); self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.selector.currentTextChanged.connect(self.load_selected)
        self.artwork_selector.currentTextChanged.connect(self._artwork_changed)
        self.print_width.textChanged.connect(self._update_print_height)
        self.objectives.currentItemChanged.connect(self._selection_changed)
        self.stage_rule.currentTextChanged.connect(self._rule_changed)
        self.any_n.valueChanged.connect(self._count_changed)
        self.add_stage_button.clicked.connect(self.add_stage)
        self.rename_stage_button.clicked.connect(self.rename_stage)
        self.duplicate_stage_button.clicked.connect(self.duplicate_stage)
        self.delete_stage_button.clicked.connect(self.delete_stage)
        self.add_entry_button.clicked.connect(self.add_entry)
        self.duplicate_entry_button.clicked.connect(self.duplicate_entry)
        self.remove_entry_button.clicked.connect(self.remove_entry)
        self.move_up_button.clicked.connect(lambda:self._move(-1))
        self.move_down_button.clicked.connect(lambda:self._move(1))
        self.new_button.clicked.connect(self.create_game)
        self.save_button.clicked.connect(self.save_game)
        self.duplicate_button.clicked.connect(self.duplicate_game)
        self.delete_button.clicked.connect(self.delete_game)
        self._append_stage(game_config.new_stage())
        self.refresh_artworks(); self.refresh_games()

    def _append_stage(self,stage: game_config.Stage):
        node=QTreeWidgetItem(self.objectives,[stage.name,self._rule_label(stage.rule,stage.any_n),''])
        node.setData(0,ID,stage.id); node.setData(0,KIND,'stage')
        node.setData(1,RULE,stage.rule); node.setData(1,ANY_N,stage.any_n)
        for column in range(3):
            node.setBackground(column,QBrush(QColor('#e7f3f0')))
            font=node.font(column); font.setBold(True); node.setFont(column,font)
        node.setExpanded(True)
        for entry in stage.entries: self._append_entry(node,entry)
        return node

    @staticmethod
    def _rule_label(rule, count):
        return f'Any {count}' if rule=='Any N' else rule

    def _append_entry(self,stage_node,entry: game_config.ObjectiveEntry):
        node=QTreeWidgetItem(stage_node,['Objective',entry.area_id,''])
        node.setData(0,ID,entry.id); node.setData(0,KIND,'entry')
        node.setData(1,AREA,entry.area_id); node.setData(2,OVERRIDE,entry.points)
        self._update_entry_label(node)
        self._point_widget(node)
        stage_node.setExpanded(True)
        return node

    def _update_entry_label(self,node):
        area=node.data(1,AREA)
        label,default=self._areas.get(area,(f'{area} (missing)',0))
        node.setText(1,label); node.setData(2,DEFAULT,default)

    def _point_widget(self,node):
        default=node.data(2,DEFAULT); override=node.data(2,OVERRIDE)
        spin=QSpinBox(self.objectives); spin.setRange(INHERIT,10000)
        spin.setSpecialValueText(f'Default ({default})')
        spin.setValue(INHERIT if override is None else override)
        spin.valueChanged.connect(lambda value,item=node:item.setData(2,OVERRIDE,None if value==INHERIT else value))
        self.objectives.setItemWidget(node,2,spin)

    def _restore_point_widgets(self):
        for i in range(self.objectives.topLevelItemCount()):
            stage=self.objectives.topLevelItem(i)
            for j in range(stage.childCount()): self._point_widget(stage.child(j))

    def _selected_stage(self):
        node=self.objectives.currentItem()
        if node is None: return self.objectives.topLevelItem(0)
        return node if node.data(0,KIND)=='stage' else node.parent()

    def _selection_changed(self,node,_old):
        stage=self._selected_stage()
        self.stage_rule.blockSignals(True); self.any_n.blockSignals(True)
        self.stage_rule.setCurrentText(stage.data(1,RULE) if stage else 'Any One')
        self.any_n.setValue(stage.data(1,ANY_N) or 1 if stage else 1)
        self.any_n.setEnabled(bool(stage and stage.data(1,RULE)=='Any N'))
        self.rule_help.setText(
            RULE_HELP.get(stage.data(1,RULE),'Stages configure objectives; rounds record timed sessions.')
            if stage else 'No stages. Use Add Stage before saving; rounds are session records.')
        self.stage_rule.blockSignals(False); self.any_n.blockSignals(False)

    def _rule_changed(self,rule):
        stage=self._selected_stage()
        if stage is None: return
        stage.setData(1,RULE,rule)
        stage.setData(1,ANY_N,self.any_n.value() if rule=='Any N' else None)
        stage.setText(1,self._rule_label(rule,stage.data(1,ANY_N)))
        self.any_n.setEnabled(rule=='Any N')
        self.rule_help.setText(RULE_HELP[rule])

    def _count_changed(self,value):
        stage=self._selected_stage()
        if stage is not None and stage.data(1,RULE)=='Any N':
            stage.setData(1,ANY_N,value)
            stage.setText(1,self._rule_label('Any N',value))

    def refresh_artworks(self):
        choice=self.artwork_selector.currentData() or self.artwork_selector.currentText()
        self.artwork_selector.blockSignals(True); self.artwork_selector.clear()
        self.artwork_selector.addItems(artwork.list_presets(self.artwork_root))
        if choice and self.artwork_selector.findText(choice)<0: self.artwork_selector.addItem(f'{choice} (missing)',choice)
        index=self.artwork_selector.findData(choice)
        if index<0: index=self.artwork_selector.findText(choice)
        if index>=0: self.artwork_selector.setCurrentIndex(index)
        self.artwork_selector.blockSignals(False)
        self._artwork_changed()

    def _artwork_changed(self):
        name=self.artwork_selector.currentData() or self.artwork_selector.currentText()
        self._areas={}
        self.area_selector.clear()
        try:
            preset=artwork.load_preset(name,self.artwork_root)
            self._areas={shape.key:(f'{shape.area_name or shape.key} ({shape.kind})',shape.default_arcade_points) for shape in preset.geometry}
            for key,(label,_default) in self._areas.items(): self.area_selector.addItem(label,key)
        except (OSError,ValueError) as exc: self.status.setText(f'Artwork unavailable: {exc}')
        for i in range(self.objectives.topLevelItemCount()):
            stage=self.objectives.topLevelItem(i)
            for j in range(stage.childCount()): self._update_entry_label(stage.child(j))
        self._restore_point_widgets(); self._update_print_height()

    def _update_print_height(self):
        width=self.print_width.text().strip()
        if not width: self.print_height.clear(); return
        name=self.artwork_selector.currentData() or self.artwork_selector.currentText()
        try: self.print_height.setText(game_config.PrintSize.proportional(width,artwork.load_preset(name,self.artwork_root).image_size).height)
        except (OSError,ValueError): self.print_height.setText('Invalid width or artwork')

    def refresh_games(self,selected=None):
        choice=selected or self.selector.currentText()
        self.selector.blockSignals(True); self.selector.clear(); self.selector.addItems(game_config.list_games(self.game_root))
        index=self.selector.findText(choice)
        if index>=0: self.selector.setCurrentIndex(index)
        self.selector.blockSignals(False)
        if self.selector.count(): self.load_selected(self.selector.currentText())
        else:
            self.current=None; self.objectives.clear(); self._append_stage(game_config.new_stage()); self.status.setText('No game configurations saved.')

    def load_selected(self,name):
        if not name:return
        try: config=game_config.load_game(name,self.game_root)
        except (OSError,ValueError) as exc: self.status.setText(f'Could not load game: {exc}'); return
        self.current=config
        self.artwork_selector.blockSignals(True)
        index=self.artwork_selector.findData(config.artwork_name)
        if index<0:index=self.artwork_selector.findText(config.artwork_name)
        if index<0:self.artwork_selector.addItem(f'{config.artwork_name} (missing)',config.artwork_name);index=self.artwork_selector.count()-1
        self.artwork_selector.setCurrentIndex(index); self.artwork_selector.blockSignals(False)
        self._artwork_changed()
        self.print_width.setText(config.print_size.width if config.print_size else '')
        self.overlap.setCurrentText(config.overlap_policy)
        self.duration.setValue(config.round_duration_s or 0);self.repeat_delay.setValue(config.repeat_delay_s)
        self.retain_markers.setChecked(config.retain_markers)
        self.objectives.clear()
        for stage in config.stages:self._append_stage(stage)
        self._selection_changed(None,None)
        problem=config.artwork_problem(self.artwork_root)
        self.status.setText(f'Artwork needs review: {problem}' if problem else f'Loaded {name}.')

    def _collect(self,name):
        stages=[]
        for i in range(self.objectives.topLevelItemCount()):
            node=self.objectives.topLevelItem(i)
            entries=tuple(game_config.ObjectiveEntry(node.child(j).data(0,ID),node.child(j).data(1,AREA),node.child(j).data(2,OVERRIDE)) for j in range(node.childCount()))
            stages.append(game_config.Stage(node.data(0,ID),node.text(0),node.data(1,RULE),node.data(1,ANY_N),entries))
        first=stages[0] if stages else None
        legacy=tuple(game_config.Objective(e.area_id,e.points) for e in first.entries) if first else ()
        size=game_config.PrintSize(self.print_width.text().strip(),self.print_height.text()) if self.print_width.text().strip() else None
        name_art=self.artwork_selector.currentData() or self.artwork_selector.currentText()
        return game_config.GameConfig(name,name_art,size,legacy,bool(first and first.rule=='Ordered'),self.overlap.currentText(),
            self.duration.value() or None,self.repeat_delay.value(),self.retain_markers.isChecked(),game_config.SCHEMA_VERSION,tuple(stages))

    def add_stage(self):
        stage=self._append_stage(game_config.new_stage(f'Stage {self.objectives.topLevelItemCount()+1}'))
        self.objectives.setCurrentItem(stage)
    def rename_stage(self):
        stage=self._selected_stage()
        if stage is None:return
        name,ok=QInputDialog.getText(self,'Rename stage','Stage name:',text=stage.text(0))
        if ok:stage.setText(0,name.strip())
    def duplicate_stage(self):
        stage=self._selected_stage()
        if stage is None:return
        original=self._stage_model(stage)
        duplicate=replace(original,id=game_config.new_stage().id,name=f'{original.name} copy',
            entries=tuple(replace(e,id=game_config.new_entry(e.area_id).id) for e in original.entries))
        node=self._append_stage(duplicate)
        moved=self.objectives.takeTopLevelItem(self.objectives.indexOfTopLevelItem(node))
        self.objectives.insertTopLevelItem(self.objectives.indexOfTopLevelItem(stage)+1,moved)
        self.objectives.setCurrentItem(moved)
    def delete_stage(self):
        stage=self._selected_stage()
        if stage is None:return
        if QMessageBox.question(self,'Delete stage',f"Delete stage '{stage.text(0)}'?",QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        self.objectives.takeTopLevelItem(self.objectives.indexOfTopLevelItem(stage))
        if self.objectives.topLevelItemCount()==0:
            self.status.setText('No stages. Use Add Stage before saving.')
            self._selection_changed(None,None)
    def add_entry(self):
        stage=self._selected_stage(); area=self.area_selector.currentData()
        if stage is None or not area:return
        node=self._append_entry(stage,game_config.new_entry(area))
        self.objectives.setCurrentItem(node)
    def duplicate_entry(self):
        node=self.objectives.currentItem()
        if node is None or node.data(0,KIND)!='entry':return
        clone=self._entry_model(node); duplicate=self._append_entry(node.parent(),replace(clone,id=game_config.new_entry(clone.area_id).id))
        parent=node.parent(); moved=parent.takeChild(parent.indexOfChild(duplicate))
        parent.insertChild(parent.indexOfChild(node)+1,moved); self._point_widget(moved)
        self.objectives.setCurrentItem(moved)
    def remove_entry(self):
        node=self.objectives.currentItem()
        if node is not None and node.data(0,KIND)=='entry':node.parent().takeChild(node.parent().indexOfChild(node))
    def _move(self,step):
        node=self.objectives.currentItem()
        if node is None:return
        parent=node.parent()
        if parent is None:
            index=self.objectives.indexOfTopLevelItem(node); destination=index+step
            if 0<=destination<self.objectives.topLevelItemCount():
                moved=self.objectives.takeTopLevelItem(index);self.objectives.insertTopLevelItem(destination,moved)
                self.objectives.setCurrentItem(moved);self._restore_point_widgets()
        else:
            index=parent.indexOfChild(node);destination=index+step
            if 0<=destination<parent.childCount():
                moved=parent.takeChild(index);parent.insertChild(destination,moved)
                self.objectives.setCurrentItem(moved);self._restore_point_widgets()
            else:
                stage_index=self.objectives.indexOfTopLevelItem(parent)+step
                if 0<=stage_index<self.objectives.topLevelItemCount():
                    other=self.objectives.topLevelItem(stage_index)
                    moved=parent.takeChild(index)
                    other.insertChild(other.childCount() if step<0 else 0,moved)
                    other.setExpanded(True)
                    self.objectives.setCurrentItem(moved)
                    self._restore_point_widgets()
    def _entry_model(self,node):return game_config.ObjectiveEntry(node.data(0,ID),node.data(1,AREA),node.data(2,OVERRIDE))
    def _stage_model(self,node):return game_config.Stage(node.data(0,ID),node.text(0),node.data(1,RULE),node.data(1,ANY_N),tuple(self._entry_model(node.child(i)) for i in range(node.childCount())))

    def create_game(self):
        name,ok=QInputDialog.getText(self,'New game','Game name:')
        if not ok:return
        name=name.strip()
        if name.casefold() in {n.casefold() for n in game_config.list_games(self.game_root)}:
            QMessageBox.warning(self,'Name exists','Choose a unique game name.');return
        try:game_config.save_game(self._collect(name),self.game_root,self.artwork_root)
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'Could not create game',str(exc));return
        self.refresh_games(name);self.games_changed.emit()
    def save_game(self):
        if self.current is None:return
        try:config=self._collect(self.current.name);config.validate(self.artwork_root)
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'Could not save game',str(exc));return
        if QMessageBox.question(self,'Overwrite game',f"Overwrite game '{config.name}'?",QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:game_config.save_game(config,self.game_root,self.artwork_root)
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'Could not save game',str(exc));return
        self.current=config;self.status.setText(f'Saved {config.name}.');self.games_changed.emit()
    def duplicate_game(self):
        if self.current is None:return
        name,ok=QInputDialog.getText(self,'Duplicate game','New game name:')
        if not ok:return
        try:game_config.duplicate_game(self.current.name,name.strip(),self.game_root)
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'Could not duplicate game',str(exc));return
        self.refresh_games(name.strip());self.games_changed.emit()
    def delete_game(self):
        if self.current is None:return
        name=self.current.name
        if QMessageBox.question(self,'Delete game',f"Delete game '{name}'?",QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:game_config.delete_game(name,self.game_root)
        except OSError as exc:QMessageBox.warning(self,'Could not delete game',str(exc));return
        self.refresh_games();self.games_changed.emit()
