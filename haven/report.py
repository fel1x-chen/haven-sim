"""Build a self-contained, read-only observation report."""

import json
from pathlib import Path


def render(history: list[dict], metadata: dict) -> str:
    if not history:
        raise ValueError("No completed rounds to replay")

    # Exclude private prompts, raw model replies and internal state from exports.
    rounds = []
    for frame in history:
        record = {k: frame[k] for k in ("day", "slot", "stock", "population", "lines", "events")}
        if "daily" in frame:
            record["daily"] = frame["daily"]
        record["residents"] = {
            key: {k: person[k] for k in ("name", "age", "site", "alive", "food", "energy", "goal")}
            for key, person in frame["residents"].items()
        }
        rounds.append(record)
    meta = {k: metadata[k] for k in ("mode", "seed", "model", "population")}
    data = json.dumps([meta, rounds], ensure_ascii=False, separators=(",", ":"))
    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    return template.replace("__HAVEN_DATA__", data.replace("<", r"\u003c"))
