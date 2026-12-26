"""Replay settled decisions from a read-only snapshot, without running any models."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from . import engine, timing
from .population import new_world


def _legacy_outcomes(frame):
    # Earlier profiles and the evidence available to a private reflection differed.
    frame["residents"] = {rid: (p["alive"], p["age"], p["site"], p["food"], p["energy"])
                          for rid, p in frame["residents"].items()}
    for i, event in enumerate(frame["events"]):
        if event["kind"] == "reflection":
            frame["events"][i] = {k: event[k] for k in ("kind", "id", "actor", "site")}


def verify(path: Path) -> tuple[int, bool]:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        next_turn, state, meta = db.execute("SELECT turn, world, metadata FROM state").fetchone()
        saved, metadata = json.loads(state), json.loads(meta)
        seed = metadata["seed"]
        legacy = metadata["mode"] == "deepseek" and not metadata.get("grounded")
        world = new_world(metadata["population"], seed)
        world["demography"] = saved["demography"]
        for key in ("long_memory", "relationships"):
            if key in metadata:
                world[key] = metadata[key]

        count = 0
        for turn, data in db.execute("SELECT turn, frame FROM frames ORDER BY turn"):
            if turn != count + 1:
                raise ValueError(f"缺少第 {count + 1} 轮结算")
            expected = json.loads(data)
            if any(e["kind"] == "extension" for e in expected["events"]):
                raise ValueError(f"第 {turn} 轮包含扩展变更，无法仅用居民决策重放")
            rows = db.execute("SELECT actor, intent FROM decisions WHERE turn = ?", (turn,))
            intents = {actor: json.loads(intent) for actor, intent in rows}
            for intent in intents.values():
                intent.pop("_input", None)
            try:
                actual = engine.resolve(world, intents, seed)
            except (ValueError, RuntimeError) as exc:
                raise ValueError(f"第 {turn} 轮无法结算 · {exc}") from exc
            if legacy:
                _legacy_outcomes(expected)
                _legacy_outcomes(actual)
            for key, value in actual.items():
                if value != expected.get(key):
                    raise ValueError(f"第 {turn} 轮结算不符 · {key}")
            count += 1

        if count != next_turn - 1:
            raise ValueError(f"第 {count + 1} 轮与存档进度不符")
        if not count:
            raise ValueError("存档没有已结算的轮次")
        if timing.now(world) != timing.now(saved) or engine.stock(world) != engine.stock(saved):
            raise ValueError(f"第 {count} 轮后的时间或总存粮与存档不符")
        return count, legacy
