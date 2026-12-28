"""Run simultaneous decisions against a frozen world, with resumable model calls."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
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


def local_groups(metadata):
    if "local" in metadata:
        return [metadata["local"]]
    return metadata.get("local_groups", [])


def local_for(metadata, actor):
    groups = local_groups(metadata)
    for group in groups:
        if actor in group["residents"]:
            return group
    if metadata.get("mode") == "local":
        return groups[0]


def _answers(call, requests, workers, metadata):
    if not requests:
        return
    error = None
    with ThreadPoolExecutor(max_workers=workers) as pool, ExitStack() as stack:
        servers = {port: stack.enter_context(ThreadPoolExecutor(max_workers=1))
                   for port in {g["port"] for g in local_groups(metadata)}}
        futures = {}
        # A shared local endpoint may only fit one model in memory at a time.
        routes = {actor: local_for(metadata, actor) for actor in requests}
        for actor in sorted(requests, key=lambda r: routes[r]["model"] if routes[r] else "",
                            reverse=call == brains.review):
            view = requests[actor]
            if local := routes[actor]:
                future = servers[local["port"]].submit(call, view, local=local)
            else:
                future = pool.submit(call, view, thinking=metadata["thinking"])
            futures[future] = actor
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
            yield futures[future], *future.result()
    if error is not None:
        raise error


def _decisions(archive, world, metadata, workers, policy):
    pending = archive.pending(with_inputs=True)
    # Finish an interrupted round with the same evidence window its first resident saw.
    distinct = all(entry.get("_input", entry).get("distinct_records", False)
                   for entry in pending.values()
                   if "_review" in entry or entry.get("_input", {}).get("source") == "model")
    reviews = {actor: entry for actor, entry in pending.items() if "_review" in entry}
    intents = {actor: entry for actor, entry in pending.items() if actor not in reviews}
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
            view = engine.observation(world, actor, distinct=distinct)
            if not metadata.get("hypotheses"):
                view.pop("beliefs", None)
            routine = view.get("routines", {}).get(world["slot"])
            if (routine and actor not in reviews and not mind.review_reason(view)
                    and not view.keys() & {"wake", "lookup", "recall"}):
                intent = {"site": routine["site"], "action": routine["action"],
                          "_input": {"source": "routine", "origin": routine["origin"]}}
            else:
                view["development"] = policy
                if metadata.get("autonomy"):
                    # Keep every option, without putting the same bed or farm first for everyone.
                    rng = Random("sites:" + actor)
                    rng.shuffle(view["sites"])
                    rng.shuffle(view["farms"])
                requests[actor] = view
                continue
        archive.record(actor, intent, {})
        intents[actor] = intent

    if metadata.get("autonomy"):
        reasons = {actor: mind.review_reason(view) for actor, view in requests.items() if actor not in reviews}
        due = {actor: requests[actor] for actor, reason in reasons.items() if reason}
        for actor, review, usage in _answers(brains.review, due, workers, metadata):
            reviews[actor] = {"_review": review | {"trigger": reasons[actor]}, "usage": usage,
                              "distinct_records": distinct}
            archive.record(actor, reviews[actor], usage)
        for actor, entry in reviews.items():
            view = requests[actor]
            view["self"]["goal"], view["pursuit"] = mind.split_review(entry["_review"])
            if change := entry["_review"].get("trait"):
                view["self"]["temperament"][change["name"]] = change["value"]

    for actor, intent, usage in _answers(brains.decide, requests, workers, metadata):
        audit = mind.audit(requests[actor])
        prior = reviews.get(actor)
        if prior:
            intent = intent | {"pursuit": prior["_review"]}
            audit["review_calls"] = prior["usage"].get("calls", 1)
            usage = brains.combine_usage(prior["usage"], usage)
        audit.update(source="model", calls=usage.get("calls", 1), usage=usage, distinct_records=distinct)
        intent = intent | {"_input": audit}
        archive.record(actor, intent, usage, prior=prior)
        intents[actor] = intent
    return intents, distinct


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
    frame["daily"], usage = daily.build(frames, use_model=mode in ("deepseek", "mixed"))
    if usage:
        frame["daily_usage"] = usage


def execute(archive: Archive, rounds: int | None, workers: int = 4, progress=None, *, policy=None, days=None) -> None:
    world, metadata = archive.load()
    if metadata["mode"] not in ("baseline", "deepseek", "mixed", "local"):
        raise ValueError("Unsupported simulation mode.")
    policy = policy or metadata.get("extensions", "off")
    if metadata["mode"] in ("baseline", "local") and policy != "off":
        raise ValueError("离线模拟不能启用 DeepSeek 工具开发。")
    if (rounds is None) == (days is None):
        raise ValueError("Specify either rounds or days")
    remaining = rounds if days is None else days
    while remaining > 0:
        if not any(person["alive"] for person in world["residents"].values()):
            break
        if world["slot"] == "am":
            extensions.publish(world)
        intents, distinct = _decisions(archive, world, metadata, workers, policy)
        choices = {}
        for actor in sorted(intents):
            intent = intents[actor]
            choice = intent.pop("_input", {})
            for key in ("expect", "receive_from", "after", "watch", "watch_board", "repeat", "pursuit", "rethink"):
                if key in intent:
                    choice[key] = intent[key]
            choices[actor] = choice
        frame = engine.resolve(world, intents, metadata["seed"], distinct=distinct)
        frame["choices"] = choices
        frame["extensions"] = policy
        if frame["slot"] == "night":
            _end_day(archive, world, frame, metadata["mode"], policy)
        if days is None or frame["slot"] == "night":
            remaining -= 1
        archive.finish(world, frame)
        if progress is not None:
            progress(frame)
