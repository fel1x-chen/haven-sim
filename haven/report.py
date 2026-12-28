"""Build a self-contained, read-only observation report."""

import json
from pathlib import Path

from .engine import RESIDENT_FIELDS


def _dataset(history, metadata):
    if not history:
        raise ValueError("No completed rounds to replay")

    # Exclude private prompts, raw model replies and internal state from exports.
    rounds = []
    for frame in history:
        record = {k: frame[k] for k in ("day", "slot", "stock", "population", "lines", "events")}
        for key in ("daily", "hour", "decisions", "choices", "commitments", "extensions", "order",
                    "assemblies", "learning", "checks", "belief_changes", "provisioned"):
            if key in frame:
                record[key] = frame[key]
        record["residents"] = {
            key: {k: person[k] for k in RESIDENT_FIELDS if k in person}
            for key, person in frame["residents"].items()
        }
        rounds.append(record)
    meta = {k: metadata[k] for k in ("mode", "seed", "model", "population")}
    if "local" in metadata:
        meta["local"] = {k: metadata["local"][k] for k in ("model", "residents")}
    if "local_groups" in metadata:
        meta["local_groups"] = [{k: group[k] for k in ("model", "residents")}
                                for group in metadata["local_groups"]]
    for key in ("long_memory", "relationships", "extensions", "hunger_feedback", "autonomy", "thinking"):
        if key in metadata:
            meta[key] = metadata[key]
    return [meta, rounds]


def render(history: list[dict], metadata: dict, *, compare=()) -> str:
    datasets = [_dataset(history, metadata)] + [_dataset(*pair) for pair in compare]
    data = json.dumps(datasets, ensure_ascii=False, separators=(",", ":"))
    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    return template.replace("__HAVEN_DATA__", data.replace("<", r"\u003c"))
