"""Versioned, camera-independent arcade game configurations."""
from __future__ import annotations
import json
import math
import re
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from . import artwork
from .storage import atomic_write_json

SCHEMA_VERSION = 2
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,79}\Z")
POLICIES = ("first listed", "highest points", "all matching")
STAGE_RULES = ("Any One", "All", "Any N", "Ordered")

@dataclass(frozen=True)
class PrintSize:
    width: str
    height: str
    def validate(self, image_size: tuple[int,int]) -> None:
        width=artwork.parse_measurement(self.width); height=artwork.parse_measurement(self.height)
        if abs(width/height-image_size[0]/image_size[1])/(image_size[0]/image_size[1])>0.0001:
            raise ValueError('Printed dimensions must retain the reference image aspect ratio (within 0.01%).')
    @classmethod
    def proportional(cls,width: str,image_size: tuple[int,int]) -> 'PrintSize':
        mm=artwork.parse_measurement(width)
        return cls(width,f'{mm*image_size[1]/image_size[0]:.6g} mm')

@dataclass(frozen=True)
class Objective:
    area_id: str
    points: int|None = None
    def validate(self) -> None:
        if (type(self.area_id) is not str or not self.area_id or len(self.area_id)>80 or
            self.points is not None and (type(self.points) is not int or not -10000<=self.points<=10000)):
            raise ValueError('Objective needs a valid area ID and optional integer point override.')

@dataclass(frozen=True)
class ObjectiveEntry:
    id: str
    area_id: str
    points: int|None = None
    def validate(self) -> None:
        _check_id(self.id)
        Objective(self.area_id,self.points).validate()

@dataclass(frozen=True)
class Stage:
    id: str
    name: str
    rule: str = 'Any One'
    any_n: int|None = None
    entries: tuple[ObjectiveEntry,...] = ()
    def validate(self) -> None:
        _check_id(self.id)
        if type(self.name) is not str or not _NAME.fullmatch(self.name) or self.rule not in STAGE_RULES:
            raise ValueError('Stage name or rule is invalid.')
        if not isinstance(self.entries,tuple) or len(self.entries)>1000:
            raise ValueError('Stage entries are invalid.')
        for entry in self.entries:
            if not isinstance(entry,ObjectiveEntry): raise ValueError('Invalid stage entry.')
            entry.validate()
        if self.rule=='Any N':
            if type(self.any_n) is not int or not 1<=self.any_n<=len(self.entries):
                raise ValueError('Any N must be between 1 and the number of available entries.')
        elif self.any_n is not None:
            raise ValueError('Only Any N stages may specify a count.')

def _check_id(value: str) -> None:
    try:
        if type(value) is not str or str(uuid.UUID(value))!=value: raise ValueError
    except (TypeError,ValueError) as exc: raise ValueError('Stage and entry IDs must be UUIDs.') from exc

def _legacy_id(name: str,kind: str,index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL,f'opendryfire/game/{name}/{kind}/{index}'))

def new_stage(name: str='Stage 1') -> Stage:
    return Stage(str(uuid.uuid4()),name)

def new_entry(area_id: str,points: int|None=None) -> ObjectiveEntry:
    return ObjectiveEntry(str(uuid.uuid4()),area_id,points)

@dataclass(frozen=True)
class GameConfig:
    name: str
    artwork_name: str
    print_size: PrintSize|None = None
    objectives: tuple[Objective,...] = ()  # compatibility view of first stage
    ordered: bool = False                   # compatibility view of first stage
    overlap_policy: str = 'first listed'
    round_duration_s: float|None = None
    repeat_delay_s: float = 0.0
    retain_markers: bool = False
    version: int = SCHEMA_VERSION
    stages: tuple[Stage,...]|None = None

    def __post_init__(self) -> None:
        if self.stages is None:
            entries=tuple(ObjectiveEntry(_legacy_id(self.name,'entry',i),o.area_id,o.points)
                          for i,o in enumerate(self.objectives))
            stage=Stage(_legacy_id(self.name,'stage',0),'Stage 1',
                        'Ordered' if self.ordered else 'Any One',None,entries)
            object.__setattr__(self,'stages',(stage,))

    def validate(self,artwork_root: Path|None=None,*,check_artwork: bool=True) -> None:
        if (type(self.name) is not str or not _NAME.fullmatch(self.name) or
            type(self.artwork_name) is not str or not _NAME.fullmatch(self.artwork_name)):
            raise ValueError('Game and artwork names must be 1-80 safe characters.')
        if (type(self.version) is not int or self.version!=SCHEMA_VERSION or
            type(self.retain_markers) is not bool or self.overlap_policy not in POLICIES):
            raise ValueError('Unsupported game configuration options.')
        for value,optional in ((self.round_duration_s,True),(self.repeat_delay_s,False)):
            if value is None and optional: continue
            if type(value) not in (int,float) or not math.isfinite(value) or value<0 or optional and value==0:
                raise ValueError('Duration must be positive; repeat delay must be nonnegative.')
        if not isinstance(self.stages,tuple) or not self.stages or len(self.stages)>100:
            raise ValueError('Game needs 1-100 stages.')
        ids=[]; area_ids=[]
        for stage in self.stages:
            if not isinstance(stage,Stage): raise ValueError('Invalid stage.')
            stage.validate(); ids.append(stage.id)
            for entry in stage.entries:
                ids.append(entry.id); area_ids.append(entry.area_id)
        if len(ids)!=len(set(ids)): raise ValueError('Stage and entry IDs must be unique.')
        if self.print_size is not None and not isinstance(self.print_size,PrintSize):
            raise ValueError('Invalid print size.')
        if check_artwork:
            preset=artwork.load_preset(self.artwork_name,artwork_root)
            problem=preset.source_problem()
            if problem: raise ValueError(problem)
            if self.print_size is not None: self.print_size.validate(preset.image_size)
            missing=set(area_ids)-{shape.key for shape in preset.geometry}
            if missing: raise ValueError(f"Artwork no longer contains objective area IDs: {', '.join(sorted(missing))}")
        elif self.print_size is not None:
            artwork.parse_measurement(self.print_size.width); artwork.parse_measurement(self.print_size.height)

    def artwork_problem(self,artwork_root: Path|None=None) -> str|None:
        try: self.validate(artwork_root)
        except (OSError,ValueError) as exc: return str(exc)
        return None

    def to_dict(self) -> dict:
        self.validate(check_artwork=False)
        return {'version':SCHEMA_VERSION,'name':self.name,'artwork_name':self.artwork_name,
                'print_size':None if self.print_size is None else vars(self.print_size),
                'stages':[{'id':s.id,'name':s.name,'rule':s.rule,'any_n':s.any_n,
                           'entries':[vars(e) for e in s.entries]} for s in self.stages],
                'overlap_policy':self.overlap_policy,'round_duration_s':self.round_duration_s,
                'repeat_delay_s':self.repeat_delay_s,'retain_markers':self.retain_markers}

    @classmethod
    def from_dict(cls,data: object) -> 'GameConfig':
        shared={'version','name','artwork_name','print_size','overlap_policy','round_duration_s','repeat_delay_s','retain_markers'}
        if not isinstance(data,dict) or type(data.get('version')) is not int:
            raise ValueError('Invalid game configuration schema.')
        version=data['version']
        expected=shared|({'objectives','ordered'} if version==1 else {'stages'} if version==2 else set())
        if version not in (1,2) or set(data)!=expected: raise ValueError('Invalid game configuration schema.')
        size=data['print_size']
        if size is not None and (not isinstance(size,dict) or set(size)!={'width','height'} or not all(type(v) is str for v in size.values())):
            raise ValueError('Invalid print size schema.')
        parsed_size=None if size is None else PrintSize(**size)
        if version==1:
            if type(data['ordered']) is not bool or not isinstance(data['objectives'],list):
                raise ValueError('Invalid flat objective schema.')
            objectives=[]
            for raw in data['objectives']:
                if not isinstance(raw,dict) or set(raw)!={'area_id','points'}: raise ValueError('Invalid flat objective schema.')
                objectives.append(Objective(**raw))
            config=cls(data['name'],data['artwork_name'],parsed_size,tuple(objectives),data['ordered'],
                       data['overlap_policy'],data['round_duration_s'],data['repeat_delay_s'],data['retain_markers'])
        else:
            if not isinstance(data['stages'],list): raise ValueError('Invalid stages schema.')
            if not data['stages']: raise ValueError('Game needs at least one stage.')
            stages=[]
            for raw in data['stages']:
                if not isinstance(raw,dict) or set(raw)!={'id','name','rule','any_n','entries'} or not isinstance(raw['entries'],list):
                    raise ValueError('Invalid stage schema.')
                entries=[]
                for item in raw['entries']:
                    if not isinstance(item,dict) or set(item)!={'id','area_id','points'}:
                        raise ValueError('Invalid stage entry schema.')
                    entries.append(ObjectiveEntry(**item))
                stages.append(Stage(raw['id'],raw['name'],raw['rule'],raw['any_n'],tuple(entries)))
            first=stages[0] if stages else None
            objectives=tuple(Objective(e.area_id,e.points) for e in first.entries) if first else ()
            config=cls(data['name'],data['artwork_name'],parsed_size,objectives,
                       bool(first and first.rule=='Ordered'),data['overlap_policy'],data['round_duration_s'],
                       data['repeat_delay_s'],data['retain_markers'],SCHEMA_VERSION,tuple(stages))
        config.validate(check_artwork=False)
        return config

def games_dir(root: Path|None=None) -> Path:
    return (root if root is not None else Path.home()/'.dryfire')/'games'
def game_path(name: str,root: Path|None=None) -> Path:
    if not _NAME.fullmatch(name): raise ValueError('Invalid game name.')
    return games_dir(root)/f'{name}.json'
def list_games(root: Path|None=None) -> list[str]:
    return sorted((p.stem for p in games_dir(root).glob('*.json') if _NAME.fullmatch(p.stem)),key=str.casefold)
def save_game(config: GameConfig,root: Path|None=None,artwork_root: Path|None=None) -> None:
    config.validate(artwork_root); atomic_write_json(game_path(config.name,root),config.to_dict())
def load_game(name: str,root: Path|None=None) -> GameConfig:
    return GameConfig.from_dict(json.loads(game_path(name,root).read_text(encoding='utf-8')))
def duplicate_game(name: str,new_name: str,root: Path|None=None) -> GameConfig:
    if new_name.casefold() in {item.casefold() for item in list_games(root)}: raise ValueError('Destination game already exists.')
    old=load_game(name,root)
    copy=replace(old,name=new_name,stages=tuple(replace(stage,id=str(uuid.uuid4()),entries=tuple(replace(e,id=str(uuid.uuid4())) for e in stage.entries)) for stage in old.stages))
    atomic_write_json(game_path(new_name,root),copy.to_dict())
    return copy
def delete_game(name: str,root: Path|None=None) -> None:
    game_path(name,root).unlink()
