"""Camera-independent arcade rounds and retained session records."""
from __future__ import annotations
import csv
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from .storage import atomic_write_json

SCHEMA_VERSION = 1

@dataclass(frozen=True)
class RoundRecord:
    elapsed_s: float
    event_count: int

    def validate(self) -> None:
        if type(self.elapsed_s) not in (int, float) or not math.isfinite(self.elapsed_s) or self.elapsed_s < 0 or type(self.event_count) is not int or self.event_count < 0:
            raise ValueError("Invalid round record.")

@dataclass(frozen=True)
class GenericSessionRecord:
    id: str
    game_name: str
    started: str
    elapsed_s: float
    rounds: tuple[RoundRecord, ...]
    version: int = SCHEMA_VERSION

    @property
    def event_count(self) -> int:
        return sum(item.event_count for item in self.rounds)

    def validate(self) -> None:
        try: uuid.UUID(self.id)
        except (TypeError, ValueError) as exc: raise ValueError("Invalid generic session ID.") from exc
        if type(self.game_name) is not str or not self.game_name or len(self.game_name) > 80 or type(self.started) is not str or not self.started or type(self.version) is not int or self.version != SCHEMA_VERSION:
            raise ValueError("Invalid generic session metadata.")
        try: datetime.fromisoformat(self.started)
        except ValueError as exc: raise ValueError("Invalid start time.") from exc
        if type(self.elapsed_s) not in (int, float) or not math.isfinite(self.elapsed_s) or self.elapsed_s < 0 or not isinstance(self.rounds, tuple):
            raise ValueError("Invalid generic session duration or rounds.")
        for item in self.rounds:
            if not isinstance(item, RoundRecord):
                raise ValueError("Invalid round record.")
            item.validate()

    def to_dict(self) -> dict:
        self.validate()
        return {"version": self.version, "id": self.id, "game_name": self.game_name,
                "started": self.started, "elapsed_s": self.elapsed_s,
                "rounds": [vars(item) for item in self.rounds]}

    @classmethod
    def from_dict(cls, data: object) -> "GenericSessionRecord":
        if not isinstance(data, dict) or set(data) != {"version", "id", "game_name", "started", "elapsed_s", "rounds"} or not isinstance(data["rounds"], list):
            raise ValueError("Invalid generic session schema.")
        rounds = []
        for item in data["rounds"]:
            if not isinstance(item, dict) or set(item) != {"elapsed_s", "event_count"}:
                raise ValueError("Invalid round schema.")
            rounds.append(RoundRecord(**item))
        record = cls(data["id"], data["game_name"], data["started"], data["elapsed_s"], tuple(rounds), data["version"])
        record.validate()
        return record

class GenericSession:
    def __init__(self, game_name: str, duration_s: float | None = None, repeat_delay_s: float = 0.0, clock=None):
        import time
        self.clock = clock or time.monotonic
        if (type(game_name) is not str or not game_name or
                (duration_s is not None and (type(duration_s) not in (int, float) or
                 not math.isfinite(duration_s) or duration_s <= 0)) or
                type(repeat_delay_s) not in (int, float) or
                not math.isfinite(repeat_delay_s) or repeat_delay_s < 0):
            raise ValueError("Invalid generic session settings.")
        self.game_name, self.duration_s, self.repeat_delay_s = game_name, duration_s, repeat_delay_s
        self.reset()

    def reset(self) -> None:
        self.state = 'idle'
        self.started_at = None
        self.started_wall = None
        self.round_started = None
        self.wait_until = None
        self.round_events = 0
        self.rounds: list[RoundRecord] = []
        self.finished: GenericSessionRecord | None = None
        self._elapsed = 0.0

    @property
    def elapsed_s(self) -> float:
        return self._elapsed if self.state == 'stopped' else (0.0 if self.started_at is None else max(0.0, self.clock() - self.started_at))

    def start(self) -> None:
        if self.state != 'idle': raise ValueError("Reset before starting another session.")
        now = self.clock()
        self.started_at = self.round_started = now
        self.started_wall = datetime.now(timezone.utc).isoformat()
        self.state = 'running'

    def add_event(self) -> None:
        self.tick()
        if self.state == 'running': self.round_events += 1

    def tick(self) -> None:
        now = self.clock()
        if self.state == 'running' and self.duration_s is not None and now - self.round_started >= self.duration_s:
            self._finish_round(self.duration_s)
            self.wait_until = self.round_started + self.duration_s + self.repeat_delay_s
            self.state = 'waiting'
        if self.state == 'waiting' and now >= self.wait_until:
            self.round_started = now
            self.round_events = 0
            self.state = 'running'

    def _finish_round(self, elapsed: float) -> None:
        self.rounds.append(RoundRecord(max(0.0, elapsed), self.round_events))
        self.round_events = 0

    def stop(self) -> GenericSessionRecord:
        if self.state not in ('running', 'waiting'): raise ValueError("Session is not active.")
        now = self.clock()
        if self.state == 'running': self._finish_round(now - self.round_started)
        self._elapsed = now - self.started_at
        self.state = 'stopped'
        self.finished = GenericSessionRecord(str(uuid.uuid4()), self.game_name,
            self.started_wall, self._elapsed, tuple(self.rounds))
        return self.finished

def records_dir(root: Path | None = None) -> Path:
    return (root if root is not None else Path.home() / '.dryfire') / 'generic-sessions'

def record_path(identifier: str, root: Path | None = None) -> Path:
    try: identifier = str(uuid.UUID(identifier))
    except (TypeError, ValueError) as exc: raise ValueError("Invalid record ID.") from exc
    return records_dir(root) / f'{identifier}.json'

def save_record(record: GenericSessionRecord, root: Path | None = None) -> None:
    atomic_write_json(record_path(record.id, root), record.to_dict())

def load_record(identifier: str, root: Path | None = None) -> GenericSessionRecord:
    return GenericSessionRecord.from_dict(json.loads(record_path(identifier, root).read_text(encoding='utf-8')))

def list_records(root: Path | None = None) -> list[str]:
    return sorted((p.stem for p in records_dir(root).glob('*.json') if _valid_id(p.stem)))

def _valid_id(value: str) -> bool:
    try: return str(uuid.UUID(value)) == value
    except ValueError: return False

def delete_record(identifier: str, root: Path | None = None) -> None:
    record_path(identifier, root).unlink()

def export_csv(records: list[GenericSessionRecord], path: Path) -> None:
    import os, tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(('id', 'game', 'started', 'elapsed_s', 'rounds', 'events'))
            for record in records:
                record.validate()
                writer.writerow((record.id, record.game_name, record.started, record.elapsed_s, len(record.rounds), record.event_count))
            stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
