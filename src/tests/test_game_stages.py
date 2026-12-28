from dataclasses import replace
import json
import pytest
from opendryfire import artwork
from opendryfire.artwork_geometry import ArtworkElement
from opendryfire.game_config import GameConfig, Objective, ObjectiveEntry, Stage, save_game, load_game, duplicate_game, new_stage, new_entry, game_path

def test_flat_migration_preserves_order_points_and_game_metadata(tmp_path):
    image=tmp_path/'neutral.png'; image.write_bytes(b'neutral')
    preset=artwork.ArtworkPreset('Neutral',str(image.resolve()),artwork.validate_source(image,600,400),(600,400),True,
        geometry=(ArtworkElement('a','rect',((1,1),(40,40))),ArtworkElement('b','circle',((80,80),(100,80)))))
    artwork.save_preset(preset,tmp_path)
    raw={'version':1,'name':'Legacy','artwork_name':'Neutral','print_size':None,
         'objectives':[{'area_id':'b','points':20},{'area_id':'a','points':None}],
         'ordered':True,'overlap_policy':'highest points','round_duration_s':20,
         'repeat_delay_s':3,'retain_markers':True}
    path=game_path('Legacy',tmp_path); path.parent.mkdir(); path.write_text(json.dumps(raw),encoding='utf-8')
    migrated=load_game('Legacy',tmp_path)
    assert migrated.stages[0].rule=='Ordered'
    assert [(e.area_id,e.points) for e in migrated.stages[0].entries]==[('b',20),('a',None)]
    assert migrated.overlap_policy=='highest points' and migrated.retain_markers
    assert load_game('Legacy',tmp_path).stages==migrated.stages
    assert json.loads(path.read_text())==raw
    save_game(migrated,tmp_path,tmp_path)
    assert json.loads(path.read_text())['version']==2
    assert load_game('Legacy',tmp_path)==migrated

def test_stages_repeated_areas_any_n_and_unique_ids(tmp_path):
    image=tmp_path/'neutral.png';image.write_bytes(b'neutral')
    art=artwork.ArtworkPreset('Neutral',str(image.resolve()),artwork.validate_source(image,200,100),(200,100),True,
        geometry=(ArtworkElement('area','rect',((1,1),(40,40))),))
    artwork.save_preset(art,tmp_path)
    first=new_entry('area',None); second=new_entry('area',31)
    stage=replace(new_stage('First'),rule='Any N',any_n=2,entries=(first,second))
    other=replace(new_stage('Second'),rule='All',entries=(new_entry('area',5),))
    config=GameConfig('Stages','Neutral',stages=(stage,other))
    save_game(config,tmp_path,tmp_path)
    assert load_game('Stages',tmp_path).stages==(stage,other)
    copy=duplicate_game('Stages','Copy',tmp_path)
    assert [(e.area_id,e.points) for e in copy.stages[0].entries]==[('area',None),('area',31)]
    assert {s.id for s in copy.stages}.isdisjoint({s.id for s in config.stages})
    assert {e.id for s in copy.stages for e in s.entries}.isdisjoint({e.id for s in config.stages for e in s.entries})
    with pytest.raises(ValueError,match='Any N'):
        replace(config,stages=(replace(stage,any_n=3),other)).validate(tmp_path)
    with pytest.raises(ValueError,match='unique'):
        replace(config,stages=(stage,replace(other,id=stage.id))).validate(tmp_path)
    artwork.delete_preset('Neutral',tmp_path)
    assert config.artwork_problem(tmp_path)
