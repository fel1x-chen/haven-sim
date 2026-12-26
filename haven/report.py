"""Build a self-contained, read-only observation report."""

import json
from pathlib import Path


def _dataset(history, metadata):
    if not history:
        raise ValueError("No completed rounds to replay")

    # Exclude private prompts, raw model replies and internal state from exports.
    rounds = []
    for frame in history:
        record = {k: frame[k] for k in ("day", "slot", "stock", "population", "lines", "events")}
        for key in ("daily", "hour", "decisions", "choices", "commitments", "extensions", "order"):
            if key in frame:
                record[key] = frame[key]
        record["residents"] = {
            key: {k: person[k] for k in ("name", "age", "site", "alive", "food", "energy", "goal", "outlook")
                  if k in person}
            for key, person in frame["residents"].items()
        }
        rounds.append(record)
    meta = {k: metadata[k] for k in ("mode", "seed", "model", "population")}
    for key in ("long_memory", "relationships", "extensions", "hunger_feedback"):
        if key in metadata:
            meta[key] = metadata[key]
    return [meta, rounds]


def render(history: list[dict], metadata: dict, *, compare=()) -> str:
    datasets = [_dataset(history, metadata)] + [_dataset(*pair) for pair in compare]
    data = json.dumps(datasets, ensure_ascii=False, separators=(",", ":"))
    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    return template.replace("__HAVEN_DATA__", data.replace("<", r"\u003c"))
