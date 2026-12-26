"""SQLite checkpoints for independent decisions and completed simulation rounds."""

import json
import sqlite3
from pathlib import Path


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class Archive:
    def __init__(self, path: Path, create: bool = False):
        path = Path(path)
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=False)
        elif not path.exists():
            raise FileNotFoundError(path)
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)
        if create:
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE state (
                    id INTEGER PRIMARY KEY CHECK (id = 1), turn INTEGER NOT NULL,
                    world TEXT NOT NULL, metadata TEXT NOT NULL
                );
                CREATE TABLE decisions (
                    turn INTEGER NOT NULL, actor TEXT NOT NULL, intent TEXT NOT NULL,
                    called INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL, PRIMARY KEY (turn, actor)
                );
                CREATE TABLE frames (turn INTEGER PRIMARY KEY, frame TEXT NOT NULL);
            """)

    def initialize(self, world: dict, metadata: dict):
        with self.db:
            self.db.execute("INSERT INTO state VALUES (1, 1, ?, ?)", (_encode(world), _encode(metadata)))

    def load(self) -> tuple[dict, dict]:
        world, metadata = self.db.execute("SELECT world, metadata FROM state").fetchone()
        return json.loads(world), json.loads(metadata)

    def record(self, actor: str, intent: dict, usage: dict):
        with self.db:
            self.db.execute("""
                INSERT INTO decisions VALUES ((SELECT turn FROM state), ?, ?, ?, ?, ?)
            """, (actor, _encode(intent), int(bool(usage)),
                  usage["prompt_tokens"] if usage else 0, usage["completion_tokens"] if usage else 0))

    def pending(self) -> dict:
        rows = self.db.execute("SELECT actor, intent FROM decisions WHERE turn = (SELECT turn FROM state)")
        return {actor: json.loads(intent) for actor, intent in rows}

    def finish(self, world: dict, frame: dict):
        # Advancing the turn retires pending decisions without erasing the audit trail.
        with self.db:
            self.db.execute("INSERT INTO frames VALUES ((SELECT turn FROM state), ?)", (_encode(frame),))
            self.db.execute("UPDATE state SET world = ?, turn = turn + 1", (_encode(world),))

    def history(self) -> list[dict]:
        return [json.loads(frame) for frame, in self.db.execute("SELECT frame FROM frames ORDER BY turn")]

    def usage(self) -> dict:
        calls, prompt, completion = self.db.execute("""
            SELECT COALESCE(SUM(called), 0), COALESCE(SUM(prompt_tokens), 0),
                   COALESCE(SUM(completion_tokens), 0) FROM decisions
        """).fetchone()
        return {"calls": calls, "prompt_tokens": prompt, "completion_tokens": completion}

    def close(self):
        self.db.close()
