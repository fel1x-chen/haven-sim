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
        else:
            self.snapshot, = self.db.execute("SELECT world FROM state").fetchone()

    def initialize(self, world: dict, metadata: dict):
        encoded = _encode(world)
        with self.db:
            self.db.execute("INSERT INTO state VALUES (1, 1, ?, ?)", (encoded, _encode(metadata)))
        self.snapshot = encoded

    def load(self) -> tuple[dict, dict]:
        world, metadata = self.db.execute("SELECT world, metadata FROM state").fetchone()
        self.snapshot = world
        return json.loads(world), json.loads(metadata)

    def save_changes(self, world):
        """Operator decisions must never replace a running or changed checkpoint."""
        encoded = _encode(world)
        with self.db:
            result = self.db.execute("""
                UPDATE state SET world = ? WHERE world = ?
                AND NOT EXISTS (SELECT 1 FROM decisions WHERE turn = state.turn)
            """, (encoded, self.snapshot))
            if result.rowcount != 1:
                raise ValueError("存档已变化或有一轮未完成，请完成结算后再操作。")
        self.snapshot = encoded

    def today(self, day):
        result = []
        for frame, in self.db.execute("SELECT frame FROM frames ORDER BY turn DESC"):
            row = json.loads(frame)
            if row["day"] != day:
                break
            result.append(row)
        return result[::-1]

    def record(self, actor: str, intent: dict, usage: dict, *, prior=None):
        values = (_encode(intent), usage.get("calls", 1) if usage else 0,
                  usage["prompt_tokens"] if usage else 0, usage["completion_tokens"] if usage else 0)
        with self.db:
            if prior is None:
                result = self.db.execute("""
                    INSERT INTO decisions SELECT turn, ?, ?, ?, ?, ? FROM state WHERE world = ?
                """, (actor, *values, self.snapshot))
            else:
                # Complete this resident's saved review exactly once, even across a restart.
                result = self.db.execute("""
                    UPDATE decisions SET intent = ?, called = ?, prompt_tokens = ?, completion_tokens = ?
                    WHERE actor = ? AND intent = ? AND turn = (SELECT turn FROM state WHERE world = ?)
                """, (*values, actor, _encode(prior), self.snapshot))
            if result.rowcount != 1:
                raise ValueError("决策期间存档已更新，请用 resume 重新读取。")

    def pending(self, *, with_inputs=False) -> dict:
        rows = self.db.execute("SELECT actor, intent FROM decisions WHERE turn = (SELECT turn FROM state)")
        intents = {actor: json.loads(intent) for actor, intent in rows}
        if not with_inputs:
            for intent in intents.values():
                intent.pop("_input", None)
        return intents

    def finish(self, world: dict, frame: dict):
        # Advancing the turn retires pending decisions without erasing the audit trail.
        encoded = _encode(world)
        with self.db:
            self.db.execute("INSERT INTO frames VALUES ((SELECT turn FROM state), ?)", (_encode(frame),))
            result = self.db.execute("UPDATE state SET world = ?, turn = turn + 1 WHERE world = ?",
                                     (encoded, self.snapshot))
            if result.rowcount != 1:
                raise ValueError("结算期间存档已更新，请用 resume 重新读取。")
        self.snapshot = encoded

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
