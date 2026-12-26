"""Run simultaneous decisions against a frozen world, with resumable model calls."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from random import Random

from . import brains, daily, developer, engine, extensions, mind, timing
from .archive import Archive


def _baseline(view, seed):
    person = view["self"]
    slot = view["slot"]
    rng = Random(f"{seed}:{view['day']}:{slot}:{person['id']}")
    if slot == "am" and person["energy"] >= 10:
        farms = view["farms"]
        if person["food"] >= 3 and rng.randrange(len(farms)) == 0:
            lines = rng.sample(farms, min(len(farms), view["capacity"]))
            return {"site": "station", "action": {"type": "use", "device": "switch",
                    "operation": "route", "args": {"lines": lines}}}
        if person["food"] <= 4:
            farm = rng.choice(farms)
            return {"site": farm, "action": {"type": "use", "device": farm, "operation": "harvest"}}
    if person["food"] == 0 or (slot != "night" and person["food"] < 3):
        market = rng.choice(["north", "south"])
        return {"site": market, "action": {"type": "take", "container": market, "item": "food", "qty": 3}}
    if slot == "night":
        bed = f"H{rng.randint(1, view['beds']):02d}"
        return {"site": bed, "action": {"type": "rest", "bed": bed}}
    return {"site": person["site"], "action": {"type": "wait"}}


def _decisions(archive, world, metadata, workers, policy):
    intents = archive.pending(with_inputs=True)
    plans = world.get("plans", {})
    requests = {}
    for actor in timing.due(world):
        if actor in intents:
            continue
        if actor in plans:
            intent = plans[actor][0] | {"_input": {"source": "plan"}}
        elif metadata["mode"] == "baseline":
            intent = _baseline(engine.observation(world, actor), metadata["seed"])
            intent["_input"] = {"source": "baseline"}
        else:
            requests[actor] = engine.observation(world, actor)
            requests[actor]["development"] = policy
            continue
        archive.record(actor, intent, {})
        intents[actor] = intent

    if not requests:
        return intents

    error = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(brains.decide, view, thinking=metadata["thinking"]): actor
                   for actor, view in requests.items()}
        for future in as_completed(futures):
            if future.cancelled():
                continue
            if future.exception() is not None:
                # Stop queued calls, but retain successful responses already in flight.
                if error is None:
                    error = future.exception()
                    for other in futures:
                        other.cancel()
                continue
            actor = futures[future]
            intent, usage = future.result()
            audit = mind.audit(requests[actor])
            audit.update(source="model", calls=usage.get("calls", 1), usage=usage)
            intent = intent | {"_input": audit}
            archive.record(actor, intent, usage)
            intents[actor] = intent
    if error is not None:
        raise error
    return intents


def _end_day(archive, world, frame, mode, policy):
    if policy != "off":
        ref = next((ref for ref, p in world.get("projects", {}).items() if p["stage"] == "pending"), None)
        if ref:
            try:
                developer.develop(world, ref, auto=policy == "auto")
            except brains.DecisionError as exc:
                extensions.transition(world, ref, "invalid", str(exc))
            frame["events"].extend(extensions.take_updates(world))
    frames = archive.today(frame["day"]) + [frame]
    frame["daily"], usage = daily.build(frames, use_model=mode == "deepseek")
    if usage:
        frame["daily_usage"] = usage


def execute(archive: Archive, rounds: int | None, workers: int = 4, progress=None, *, policy=None, days=None) -> None:
    world, metadata = archive.load()
    if metadata["mode"] not in ("baseline", "deepseek"):
        raise ValueError("Expected baseline or deepseek mode.")
    policy = policy or metadata.get("extensions", "off")
    if metadata["mode"] == "baseline" and policy != "off":
        raise ValueError("离线基准不能启用模型开发。")
    if (rounds is None) == (days is None):
        raise ValueError("Specify either rounds or days")
    remaining = rounds if days is None else days
    while remaining > 0:
        if not any(person["alive"] for person in world["residents"].values()):
            break
        if world["slot"] == "am":
            extensions.publish(world)
        intents = _decisions(archive, world, metadata, workers, policy)
        choices = {}
        for actor in sorted(intents):
            intent = intents[actor]
            choice = intent.pop("_input", {})
            for key in ("receive_from", "after", "watch"):
                if key in intent:
                    choice[key] = intent[key]
            choices[actor] = choice
        frame = engine.resolve(world, intents, metadata["seed"])
        frame["choices"] = choices
        frame["extensions"] = policy
        if frame["slot"] == "night":
            _end_day(archive, world, frame, metadata["mode"], policy)
        if days is None or frame["slot"] == "night":
            remaining -= 1
        archive.finish(world, frame)
        if progress is not None:
            progress(frame)
