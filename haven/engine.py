"""Resolve simultaneous decisions and expose individual views of Haven."""

from copy import deepcopy
from random import Random

from . import extensions
from .population import active_ids, end_day
from .settlement import farms, settle


def stock(world: dict) -> int:
    return sum(world["stores"].values()) + sum(p["food"] for p in world["residents"].values())


def observation(world: dict, actor: str) -> dict:
    people = world["residents"]
    person = people[actor]
    location = person["site"]
    keys = ("name", "age", "site", "food", "energy", "days_hungry", "goal", "co_parent")
    view = {
        "day": world["day"], "slot": world["slot"],
        "self": {"id": actor, **{k: person[k] for k in keys}},
        "nearby": {rid: p["name"] for rid, p in people.items()
                   if rid != actor and p["alive"] and p["site"] == location},
        "stores": {box: qty for box, qty in world["stores"].items()
                   if world["store_sites"].get(box, box) == location},
        "lines": world["lines"].copy(), "capacity": world["capacity"],
        "farms": farms(world), "beds": world["beds"],
        "memory": deepcopy(person.get("memory", [])),
    }
    tools = extensions.catalogue(world, actor)
    if tools:
        view["tools"] = tools
    return view


def _message(msg, actor, site, present, active, messages):
    """A reply can reach at most the original audience. None means public."""
    kind = msg.get("type")
    event = {"kind": kind, "actor": actor, "site": site, "text": msg.get("text", "")}
    if not isinstance(event["text"], str):
        raise ValueError("invalid_text")
    ref = msg.get("ref" if kind == "respond" else "reply_to")
    parent = None
    if kind == "respond" or ref is not None:
        original = messages.get(ref) if isinstance(ref, str) else None
        if original is None:
            raise ValueError("unavailable_message")
        parent = original["audience"]
        if parent is not None and actor not in parent:
            raise ValueError("unavailable_message")

    if kind == "respond":
        stance = msg.get("stance")
        if stance not in ("support", "oppose", "withdraw"):
            raise ValueError("invalid_stance")
        event.update(ref=ref, stance=stance, public=parent is None)
        return event, parent

    if kind != "say" or not event["text"].strip():
        raise ValueError("invalid_message")
    channel = msg.get("channel")
    if channel == "board":
        audience = None
    elif channel == "local":
        audience = present[site]
    elif channel == "direct":
        target = msg.get("to")
        if not isinstance(target, str) or target not in active or actor == target:
            raise ValueError("invalid_recipient")
        event["to"] = target
        audience = [actor, target]
    else:
        raise ValueError("unknown_channel")
    if parent is not None and (audience is None or not set(audience).issubset(parent)):
        raise ValueError("wider_audience")
    event["channel"] = channel
    if ref is not None:
        event["reply_to"] = ref
    if "suggested" in msg:
        event["suggested"] = msg["suggested"]
    return event, audience


def _remember(world, active, events, present):
    personal = {rid: [] for rid in active}
    shared = {rid: [] for rid in active}
    for event in events:
        kind, actor = event["kind"], event["actor"]
        record = {"day": world["day"], "slot": world["slot"], **event}
        if actor in personal:
            personal[actor].append(record)
        if kind == "action" and event["ok"] and event["action"] != "wait":
            # Witnesses see the transaction, not an actor's plan or private references.
            observed = {k: v for k, v in record.items() if k not in ("intent", "ref", "need", "duplicate_of")}
            for rid in present[event["site"]]:
                if rid != actor:
                    bucket = personal if event["details"].get("to") == rid else shared
                    bucket[rid].append(observed)
        elif kind in ("say", "respond"):
            audience = world["messages"][event["id"]]["audience"]
            observed = {k: v for k, v in record.items() if k != "site"}
            for rid in active if audience is None else audience:
                if rid != actor and rid in personal:
                    bucket = personal if audience is not None and len(audience) == 2 else shared
                    bucket[rid].append(observed)
        elif kind in ("birth", "death", "care"):
            witnesses = set(present.get(event["site"], [])) if kind != "care" else set()
            witnesses.update(event.get("parents", []))
            if event.get("provider"):
                witnesses.add(event["provider"])
            for rid in witnesses.intersection(active) - {actor}:
                personal[rid].append(record)

    for rid in active:
        person = world["residents"][rid]
        recent = shared[rid][-4:] + personal[rid]
        person["memory"] = (person.get("memory", []) + recent)[-12:]


def resolve(world: dict, intents: dict, seed: int) -> dict:
    """Mutate the world by one round and return an independent observer snapshot."""
    day, slot = world["day"], world["slot"]
    people = world["residents"]
    order = sorted(active_ids(world))
    active = set(order)
    if active != intents.keys():
        raise ValueError("Expected one intent per active resident")
    updates = extensions.take_updates(world)
    Random(f"{seed}:{day}:{slot}").shuffle(order)
    before = stock(world)
    actions = settle(world, intents, order)
    events = actions[:len(order)]
    present = {}
    for event in events:
        actor = event["actor"]
        present.setdefault(event["site"], []).append(actor)
        intent = intents[actor]
        for key in ("intent", "ref", "need"):
            if isinstance(intent.get(key), str):
                event[key] = intent[key]
        if "co_parent" in intent:
            other = intent["co_parent"]
            if other is None or (isinstance(other, str) and other in active and other != actor):
                people[actor]["co_parent"] = other

    messages = world.setdefault("messages", {})
    stances = world.setdefault("stances", {})
    first_id = world.get("next_event_id", 1)
    # All references must resolve against messages from earlier rounds.
    published = {}
    for action in actions[:len(order)]:
        actor, site = action["actor"], action["site"]
        msg = intents[actor].get("message")
        if msg is None:
            continue
        try:
            if not isinstance(msg, dict):
                raise ValueError("invalid_message")
            event, audience = _message(msg, actor, site, present, active, messages)
        except ValueError as exc:
            events.append({"kind": "rejected", "actor": actor, "site": site,
                           "ok": False, "reason": str(exc), "text": str(exc)})
            continue
        if event["kind"] == "respond":
            positions = stances.setdefault(event["ref"], {})
            if event["stance"] == "withdraw":
                positions.pop(actor, None)
            else:
                positions[actor] = event["stance"]
        published[f"E{first_id + len(events)}"] = {**event, "audience": audience}
        events.append(event)
    messages.update(published)
    events.extend(actions[len(order):])
    if slot == "night":
        events.extend(end_day(world, Random(f"{seed}:{day}:population")))

    for i, event in enumerate(events, first_id):
        event["id"] = f"E{i}"
    world["next_event_id"] = first_id + len(events)
    extensions.collect(world, events)
    harvested = sum(e["details"]["qty"] for e in events if e.get("action") == "harvest" and e["ok"])
    consumed = sum(e["ate"] for e in events if e["kind"] == "night")
    consumed += sum(e["qty"] for e in events if e["kind"] == "care")
    after = stock(world)
    if before + harvested - consumed != after:
        raise RuntimeError("Food balance mismatch")
    _remember(world, active, events, present)
    world["slot"] = {"am": "pm", "pm": "night", "night": "am"}[slot]
    world["day"] += int(slot == "night")
    return {
        "day": day, "slot": slot, "stock": after, "order": order,
        "population": sum(r["alive"] for r in people.values()),
        "events": updates + deepcopy(events), "lines": world["lines"].copy(),
        "residents": {rid: {k: p[k] for k in ("name", "age", "site", "food", "energy", "goal", "alive")}
                      for rid, p in people.items()},
    }
