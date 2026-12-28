"""Verify or branch a read-only snapshot without running any models."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3

from . import engine, timing
from .archive import Archive, _encode
from .population import new_world


def _legacy_outcomes(frame):
    # Earlier profiles and the evidence available to a private reflection differed.
    frame["residents"] = {rid: (p["alive"], p["age"], p["site"], p["food"], p["energy"])
                          for rid, p in frame["residents"].items()}
    for i, event in enumerate(frame["events"]):
        if event["kind"] == "reflection":
            frame["events"][i] = {k: event[k] for k in ("kind", "id", "actor", "site")}


@contextmanager
def _snapshot(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        next_turn, state, meta = db.execute("SELECT turn, world, metadata FROM state").fetchone()
        saved, metadata = json.loads(state), json.loads(meta)
        if next_turn == 1:
            raise ValueError("存档没有已结算的轮次")
        legacy = metadata["mode"] == "deepseek" and not metadata.get("grounded")
        yield db, next_turn - 1, saved, metadata, legacy


def _replay(db, through, saved, metadata, legacy):
    seed = metadata["seed"]
    world = new_world(metadata["population"], seed, learning=saved.get("learning", False),
                      inquiry=saved.get("inquiry", False), provisioned=saved.get("provisioned", False))
    world["demography"] = saved["demography"]
    for key in ("long_memory", "relationships"):
        if key in metadata:
            world[key] = metadata[key]

    for turn in range(1, through + 1):
        frame = db.execute("SELECT frame FROM frames WHERE turn = ?", (turn,)).fetchone()
        if frame is None:
            raise ValueError(f"缺少第 {turn} 轮结算")
        expected = json.loads(frame[0])
        if any(e["kind"] == "extension" for e in expected["events"]):
            raise ValueError(f"第 {turn} 轮包含扩展变更，无法仅用居民决策重放")
        rows = db.execute("SELECT actor, intent FROM decisions WHERE turn = ?", (turn,))
        intents = {actor: json.loads(intent) for actor, intent in rows}
        for intent in intents.values():
            intent.pop("_input", None)
        try:
            actual = engine.resolve(world, intents, seed, distinct=expected.get("distinct_records", False))
        except (ValueError, RuntimeError) as exc:
            raise ValueError(f"第 {turn} 轮无法结算 · {exc}") from exc
        if legacy:
            _legacy_outcomes(expected)
            _legacy_outcomes(actual)
        if actual.get("belief_changes") != expected.get("belief_changes"):
            raise ValueError(f"第 {turn} 轮私人判断变更不符")
        for key, value in actual.items():
            if value != expected.get(key):
                raise ValueError(f"第 {turn} 轮结算不符 · {key}")
    return world


def verify(path: Path) -> tuple[int, bool]:
    with _snapshot(path) as (db, count, saved, metadata, legacy):
        world = _replay(db, count, saved, metadata, legacy)
        if db.execute("SELECT count(*) FROM frames").fetchone()[0] != count:
            raise ValueError("结算记录与存档进度不符")
        if timing.now(world) != timing.now(saved) or engine.stock(world) != engine.stock(saved):
            raise ValueError(f"第 {count} 轮后的时间或总存粮与存档不符")
        if saved.get("inquiry") and world.get("commons") != saved.get("commons"):
            raise ValueError(f"第 {count} 轮后的公开记录与存档不符")
        if any(p.get("beliefs") != saved["residents"][rid].get("beliefs") for rid, p in world["residents"].items()):
            raise ValueError(f"第 {count} 轮后的私人判断与存档不符")
        if saved.get("provisioned") and any(
                (r["home"], r["food"]) != (saved["residents"][rid]["home"], saved["residents"][rid]["food"])
                for rid, r in world["residents"].items()):
            raise ValueError(f"第 {count} 轮后的住处或个人存粮与存档不符")
        return count, legacy


def fork(path: Path, output: Path, turn: int | None = None, *, hypotheses=False) -> int:
    """Start an independent archive immediately after a settled turn."""
    if output.exists():
        raise FileExistsError(output)
    with _snapshot(path) as (db, last, world, metadata, legacy):
        if hypotheses:
            if not (metadata.get("autonomy") and world.get("learning") and world.get("long_memory", True)):
                raise ValueError("--hypotheses 需要自主决策和长期记忆的存档。")
            metadata["hypotheses"] = True
        if turn is None:
            turn = last
        if not 1 <= turn <= last:
            raise ValueError(f"请选择已结算的轮次 1 至 {last}")
        if turn < last:
            if legacy:
                raise ValueError("旧版存档无法完整核对私人记忆，只能从最后一轮分支")
            world = _replay(db, turn, world, metadata, legacy)
        elif db.execute("SELECT count(*) FROM frames WHERE turn BETWEEN 1 AND ?", (last,)).fetchone()[0] != last:
            raise ValueError("结算记录与存档进度不符")
        with closing(Archive(output, create=True)) as branch, branch.db:
            branch.db.execute("INSERT INTO state VALUES (1, ?, ?, ?)", (turn + 1, _encode(world), _encode(metadata)))
            branch.db.executemany("INSERT INTO frames VALUES (?, ?)",
                                  db.execute("SELECT * FROM frames WHERE turn <= ?", (turn,)))
            branch.db.executemany("INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?)",
                                  db.execute("SELECT * FROM decisions WHERE turn <= ?", (turn,)))
        return turn
