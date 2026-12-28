"""Resolve simultaneous decisions and expose individual views of Haven."""

from copy import deepcopy
from random import Random

from . import agreements, beliefs, commons, exchange, extensions, mind, objects, skills, timing
from .population import active_ids, end_day
from .settlement import farms, settle, sites


RESIDENT_FIELDS = ("name", "age", "site", "food", "energy", "days_hungry", "goal", "outlook", "alive",
                   "temperament", "parents", "carers", "co_parent", "skills", "home")


def stock(world: dict) -> int:
    return (sum(world["stores"].values()) + sum(p["food"] for p in world["residents"].values())
            + sum(o["food"] for o in world.get("objects", {}).values())
            + sum(r["food"] for r in world.get("commons", {}).values())
            + sum(r["reserve"] for p in world.get("projects", {}).values()
                  if "source" in p.get("spec", {}) for r in p.get("records", {}).values()))


def observation(world: dict, actor: str, *, distinct=True) -> dict:
    people = world["residents"]
    person = people[actor]
    location = person["site"]
    keys = ("name", "age", "site", "food", "energy", "days_hungry", "goal", "co_parent")
    view = {
        "day": world["day"], "slot": world["slot"], "hour": timing.hour(world),
        "self": {"id": actor, **{k: person[k] for k in keys}},
        "nearby": {rid: p["name"] for rid, p in people.items()
                   if rid != actor and p["alive"] and p["site"] == location},
        "stores": {box: qty for box, qty in world["stores"].items()
                   if world["store_sites"].get(box, box) == location},
        "lines": [] if world["slot"] == "am" else world["lines"].copy(), "capacity": world["capacity"],
        "farms": farms(world), "beds": world["beds"], "sites": sorted(sites(world)),
        "memory": deepcopy(person.get("memory", [])),
    }
    tools = extensions.catalogue(world, actor)
    if offers := exchange.visible(world, actor):
        view["exchanges"] = offers
    if records := commons.visible(world, actor, distinct=distinct):
        view["commons"] = records
    if world.get("inquiry"):
        view["inquiry"] = True
    if world.get("provisioned"):
        view["provisioned"] = True
        view["self"]["home"] = person["home"]
        del view["self"]["days_hungry"]
        if location.startswith("H"):
            view["occupant"] = next((rid for rid, p in people.items() if p["home"] == location), None)
    if tools:
        view["tools"] = tools
    requests = [{"ref": ref, "need": p["need"], "stage": p["stage"], "note": p.get("note", "")}
                for ref, p in world.get("projects", {}).items()
                if actor in p["requesters"] and p["stage"] != "released"]
    if requests:
        view["requests"] = requests[-3:]
    if "materials" in world:
        view.update(deepcopy(objects.visible(world, actor)))
    if world.get("learning"):
        view["self"]["skills"] = person.get("skills", {}).copy()
        view["effort"] = {k: skills.cost(world, actor, k, cost)
                          for k, cost in (("harvest", 10), ("route", 10), ("build", 6))}
        view["effort"]["make"] = [skills.cost(world, actor, "make", 2 * n) for n in range(1, 9)]
    if actor in world.get("alarms", {}):
        view["wake"] = world["alarms"][actor].copy()
    if actor in world.get("routines", {}):
        view["routines"] = deepcopy(world["routines"][actor])
    view["self"]["outlook"] = person.get("outlook", person["goal"])
    if "temperament" in person:
        view["self"]["temperament"] = person["temperament"].copy()
    if "pursuit" in person:
        view["pursuit"] = person["pursuit"].copy()
        view["results"] = deepcopy(person["results"])
    view.update(mind.recall(world, actor, view["nearby"], legacy=not distinct))
    if world.get("learning") and world.get("long_memory", True) and view.get("results"):
        view["feedback"] = mind.feedback(person, actor, view["hour"])
        view["beliefs"] = beliefs.visible(world, actor)
    if not world.get("provisioned") and not person["food"]:
        actions = [e for e in view["memory"] if e["kind"] == "action" and e["actor"] == actor]
        view["outcome"] = {
            "recent_actions": [{k: e[k] for k in ("id", "action", "ok")} for e in actions[-3:]],
            "food": person["food"], "days_hungry": person["days_hungry"],
        }
        if world["demography"] == "natural":
            view["outcome"]["hunger_limit"] = world["population_rules"]["hunger_limit"]
    return view


def _message(msg, actor, site, present, active, world):
    """A reply can reach at most the original audience. None means public."""
    messages = world["messages"]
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

    if "promise" in msg:
        promise = msg["promise"]
        if (promise["site"] not in sites(world)
                or agreements.when(promise) <= (world["day"], timing.hour(world))):
            raise ValueError("invalid_promise")
        event["promise"] = promise
    if "proof" in msg:
        proof = mind.receipt(world, actor, msg["proof"])
        if proof:
            event["proof"] = proof
        else:
            event["proof_unavailable"] = True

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
    if "delegate" in msg:
        other = msg["delegate"]
        if other not in active or other == actor or (audience is not None and other not in audience):
            raise ValueError("invalid_recipient")
        event["delegate"] = other
    return event, audience


def _remember(world, active, events, present, decisions, lessons, checks):
    personal = {rid: [] for rid in active}
    shared = {rid: [] for rid in active}
    actions = {e["actor"]: e for e in events if e["kind"] == "action"}
    for event in events:
        kind, actor = event["kind"], event["actor"]
        record = {"day": world["day"], "slot": world["slot"], "hour": timing.hour(world), **event}
        record.pop("can_give", None)
        if kind == "action":
            own = record | {"learning": lessons[actor]} if actor in lessons else record
            if actor in checks:
                own = own | {"check": checks[actor]["claim"]}
            personal[actor].append(mind.personal_action(world["residents"][actor], own, decisions[actor]))
        elif actor in personal:
            personal[actor].append(record)
        if kind == "action" and event["ok"] and event["action"] != "wait":
            observed = {k: v for k, v in record.items() if k not in ("intent", "ref", "need", "duplicate_of")}
            if event["action"] == "exchange":
                terms = event["details"]
                other = terms["buyer"] if actor == terms["seller"] else terms["seller"]
                personal[other].append(observed)
                continue
            for rid in present[event["site"]]:
                if rid != actor:
                    bucket = personal if event["details"].get("to") == rid else shared
                    bucket[rid].append(observed)
        elif kind in ("say", "respond"):
            audience = world["messages"][event["id"]]["audience"]
            observed = {k: v for k, v in record.items() if k != "site"}
            observed["speaker"] = world["residents"][actor]["name"]
            if event.get("channel") == "local" and actions[actor]["action"] != "exchange":
                # Keep the visible outcome attached even if other voices crowd out the action.
                action = actions[actor]
                onsite = {k: action[k] for k in ("id", "action", "ok", "site")}
                if action["ok"] and action["details"]:
                    onsite["details"] = action["details"]
                observed["onsite"] = onsite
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
        mind.perceive(person, rid, shared[rid], personal[rid])


def resolve(world: dict, intents: dict, seed: int, *, distinct=True) -> dict:
    """Mutate the world by one round and return an independent observer snapshot."""
    day, slot, hour = world["day"], world["slot"], timing.hour(world)
    people = world["residents"]
    order = sorted(active_ids(world))
    active = set(order)
    due = set(timing.due(world))
    if due != intents.keys():
        raise ValueError("Expected one intent per resident due to decide")
    decisions = intents
    views = {rid: observation(world, rid, distinct=distinct) for rid, intent in decisions.items()
             if "reflection" in intent or "learn_from" in intent or "check" in intent
             or "hypothesis" in intent or "reconsider" in intent
             or (world.get("inquiry") and isinstance(intent.get("action"), dict)
                 and intent["action"].get("type") == "record" and intent["action"].get("operation") in ("create", "write"))
             or isinstance(intent.get("message"), dict) and "source" in intent["message"]}
    intents = {**decisions, **{rid: {"site": people[rid]["site"], "action": {"type": "wait"}}
                              for rid in active - due}}
    updates = extensions.take_updates(world)
    moment = slot if slot != "event" else str(hour)
    Random(f"{seed}:{day}:{moment}").shuffle(order)
    before = stock(world)
    matter = objects.matter(world)
    actions = settle(world, intents, order)
    events = [e for e in actions[:len(order)] if e["actor"] in due]
    present = {}
    lessons = {}
    for event in actions[:len(order)]:
        actor = event["actor"]
        present.setdefault(event["site"], []).append(actor)
        intent = intents[actor]
        if world.get("learning") and "learn_from" in intent:
            if lesson := mind.learning(views[actor], intent["learn_from"], event):
                lessons[actor] = lesson
        if "pursuit" in intent:
            people[actor]["goal"], people[actor]["pursuit"] = mind.split_review(intent["pursuit"])
            if change := intent["pursuit"].get("trait"):
                people[actor]["temperament"][change["name"]] = change["value"]
        if intent.get("rethink"):
            people[actor]["pursuit"]["rethink"] = True
        if actor in decisions and actor not in world.get("plans", {}):
            for key in ("lookup", "recall"):
                people[actor].pop(key, None)
                if key in intent:
                    people[actor][key] = intent[key]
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
            event, audience = _message(msg, actor, site, present, active, world)
        except ValueError as exc:
            events.append({"kind": "rejected", "actor": actor, "site": site,
                           "ok": False, "reason": str(exc), "text": str(exc)})
            continue
        if "source" in msg:
            citation = mind.transmission(world, views[actor], msg["source"], audience)
            if citation:
                event["source"] = citation
            else:
                event["source_unavailable"] = True
        if event["kind"] == "respond":
            positions = stances.setdefault(event["ref"], {})
            if event["stance"] == "withdraw":
                positions.pop(actor, None)
            else:
                positions[actor] = event["stance"]
        published[f"E{first_id + len(events)}"] = {**event, "audience": audience, "day": day,
                                                   "slot": slot, "hour": hour}
        events.append(event)
    messages.update(published)
    for actor in order:
        if "reflection" in intents[actor]:
            events.append(mind.reflect(world, actor, intents[actor]["reflection"], views[actor]))
    events.extend(actions[len(order):])
    if slot == "night":
        events.extend(end_day(world, Random(f"{seed}:{day}:population")))
        commons.retire(world, events)

    checks = {}
    changes = {}
    for i, event in enumerate(events, first_id):
        event["id"] = f"E{i}"
        if event["kind"] == "action":
            actor = event["actor"]
            intent = decisions[actor]
            if "hypothesis" in intent or "reconsider" in intent:
                changes[actor] = beliefs.register(people[actor], intent, event, views[actor])
        if world.get("inquiry") and event["kind"] == "action":
            if (event["ok"] and event["action"] == "record"
                    and event["details"]["operation"] in ("create", "write")):
                commons.publish(world, event, views[actor], intent["action"].get("source"))
            if "check" in intent:
                if check := mind.check(views[actor], intent, event):
                    checks[actor] = check
    world["next_event_id"] = first_id + len(events)
    extensions.collect(world, events)
    harvested = sum(e["details"]["qty"] for e in events if e.get("action") == "harvest" and e["ok"])
    consumed = sum(e["ate"] for e in events if e["kind"] == "night" and e.get("meal") != "basic")
    consumed += sum(e["qty"] for e in events if e["kind"] == "care" and e.get("meal") != "basic")
    after = stock(world)
    if before + harvested - consumed != after:
        raise RuntimeError("Food balance mismatch")
    if objects.matter(world) != matter:
        raise RuntimeError("Material balance mismatch")
    _remember(world, active, events, present, decisions, lessons, checks)
    mind.remember(world, events)
    outcomes = agreements.settle(world, events, decisions, day, hour)
    timing.advance(world, decisions, events)
    for e in events:
        if e["kind"] in ("say", "respond"):
            e["audience"] = messages[e["id"]]["audience"]
    return {
        "day": day, "slot": slot, "hour": hour, "decisions": len(due), "stock": after, "order": order,
        "population": sum(r["alive"] for r in people.values()),
        **({"provisioned": True} if world.get("provisioned") else {}),
        **({"distinct_records": True} if distinct else {}),
        "commitments": outcomes,
        **({"checks": deepcopy(checks)} if world.get("inquiry") else {}),
        **({"belief_changes": changes} if changes else {}),
        **({"learning": lessons} if lessons else {}),
        **({"assemblies": deepcopy(world["assemblies"])} if "assemblies" in world else {}),
        "events": updates + deepcopy(events), "lines": world["lines"].copy(),
        "residents": {rid: {k: deepcopy(p[k]) for k in RESIDENT_FIELDS if k in p}
                      for rid, p in people.items()},
    }
