"""Run simultaneous decisions against a frozen world, with resumable model calls."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from random import Random

from . import brains, daily, developer, engine, extensions
from .archive import Archive
from .population import active_ids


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


def _decisions(archive, world, metadata, workers):
    intents = archive.pending()
    plans = world.get("plans", {})
    requests = {}
    for actor in active_ids(world):
        if actor in intents:
            continue
        if actor in plans:
            intent = plans[actor][0]
        elif metadata["mode"] == "baseline":
            intent = _baseline(engine.observation(world, actor), metadata["seed"])
        else:
            requests[actor] = engine.observation(world, actor)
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
            archive.record(actor, intent, usage)
            intents[actor] = intent
    if error is not None:
        raise error
    return intents


def _next_plans(world, intents, events):
    interrupted = set()
    for event in events:
        if event.get("ok") is False:
            interrupted.add(event["actor"])
        if event.get("channel") == "direct":
            interrupted.add(event["to"])
        if event["kind"] == "respond":
            audience = world["messages"][event["id"]]["audience"]
            if audience and len(audience) == 2:
                interrupted.update(set(audience) - {event["actor"]})
        if event["kind"] == "birth":
            interrupted.update(event["parents"])

    prior = world.get("plans", {})
    plans = {}
    for actor, intent in intents.items():
        person = world["residents"][actor]
        if actor in interrupted or not person["alive"] or person["food"] == 0:
            continue
        remaining = prior[actor][1:] if actor in prior else intent.get("plan", [])
        if remaining:
            plans[actor] = remaining
    return plans


def _end_day(archive, world, frame, mode, policy):
    if policy != "off":
        ref = next((ref for ref, p in world.get("projects", {}).items() if p["stage"] == "pending"), None)
        if ref:
            try:
                developer.develop(world, ref, auto=policy == "auto")
            except brains.DecisionError as exc:
                extensions.transition(world, ref, "invalid", str(exc))
            frame["events"].extend(extensions.take_updates(world))
    frames = [f for f in archive.previous_two() if f["day"] == frame["day"]] + [frame]
    frame["daily"], usage = daily.build(frames, use_model=mode == "deepseek")
    if usage:
        frame["daily_usage"] = usage


def execute(archive: Archive, rounds: int, workers: int = 4, progress=None, *, policy=None) -> None:
    world, metadata = archive.load()
    if metadata["mode"] not in ("baseline", "deepseek"):
        raise ValueError("Expected baseline or deepseek mode.")
    policy = policy or metadata.get("extensions", "off")
    if metadata["mode"] == "baseline" and policy != "off":
        raise ValueError("离线基准不能启用模型开发。")
    for _ in range(rounds):
        if not any(person["alive"] for person in world["residents"].values()):
            break
        if world["slot"] == "am":
            extensions.publish(world)
        intents = _decisions(archive, world, metadata, workers)
        frame = engine.resolve(world, intents, metadata["seed"])
        world["plans"] = _next_plans(world, intents, frame["events"])
        if frame["slot"] == "night":
            _end_day(archive, world, frame, metadata["mode"], policy)
        archive.finish(world, frame)
        if progress is not None:
            progress(frame)
