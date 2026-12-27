"""Decision deadlines and interruptions, independent of meal and production times."""

from .population import active_ids


HOURS = {"am": 6, "pm": 12, "night": 20}


def hour(world):
    return world["hour"] if world["slot"] == "event" else HOURS[world["slot"]]


def now(world):
    return (world["day"] - 1) * 24 + hour(world)


def next_slots(h):
    return sorted(((at - h) % 24 or 24, slot) for slot, at in HOURS.items())


def _daylight(t):
    day, h = divmod(t, 24)
    if h > 20:
        return (day + 1) * 24 + 6
    return day * 24 + max(6, h)


def due(world):
    alarms = world.get("alarms", {})
    plans = world.get("plans", {})
    t = now(world)
    return [rid for rid in active_ids(world)
            if (world["slot"] != "event" and (rid in plans or rid not in alarms))
            or (rid in alarms and alarms[rid]["at"] <= t)]


def released(world, project):
    """The new tool is available before morning observations, including for its requesters."""
    for actor in project.get("requesters", {}):
        world.get("plans", {}).pop(actor, None)
        world.get("routines", {}).pop(actor, None)
        if actor in world.get("alarms", {}):
            world["alarms"][actor] = {"at": now(world), "reason": "released", "tool": project["spec"]["name"]}


def _interruptions(world, events):
    hits = {}
    alarms = world["alarms"]
    for e in events:
        actor = e["actor"]
        if e.get("ok") is False and e["kind"] != "reflection":
            hits[actor] = {"reason": "failed"}
        if e.get("channel") == "direct":
            hits[e["to"]] = {"reason": "direct"}
        if e["kind"] == "respond" or "reply_to" in e:
            parent = world["messages"][e.get("ref") or e["reply_to"]]
            audience = world["messages"][e["id"]]["audience"]
            if parent["actor"] != actor and (audience is None or parent["actor"] in audience):
                hits[parent["actor"]] = {"reason": "reply"}
        if e.get("channel") == "board" or (e["kind"] == "respond" and e["public"]):
            text = e["text"].casefold()
            for rid, alarm in alarms.items():
                if rid != actor and "watch_board" in alarm and alarm["watch_board"].casefold() in text:
                    hits[rid] = {"reason": "board", "ref": e["id"]}
        if e["kind"] == "birth":
            hits.update(dict.fromkeys(e["parents"], {"reason": "birth"}))
        if e["kind"] == "action" and e["ok"] and e["details"].get("to"):
            hits[e["details"]["to"]] = {"reason": "delivery"}
        if e.get("action") == "exchange" and e["ok"]:
            terms = e["details"]
            other = terms["buyer"] if actor == terms["seller"] else terms["seller"]
            hits[other] = {"reason": "exchange", "ref": e["id"]}
        if e.get("action") == "invoke" and e["ok"]:
            for rid, alarm in alarms.items():
                if rid != actor and alarm.get("watch") == e["details"]["name"]:
                    hits[rid] = {"reason": "tool_changed"}
    return hits


def advance(world, decisions, events):
    t = now(world)
    alarms = world.setdefault("alarms", {})
    plans = world.setdefault("plans", {})
    routines = world.setdefault("routines", {})
    actions = {e["actor"]: e for e in events if e["kind"] == "action"}
    for actor, intent in decisions.items():
        if "pursuit" in intent or intent.get("repeat") == 0:
            routines.pop(actor, None)
        if intent.get("repeat"):
            # Only repeat the operation explicitly selected, never a message or consent.
            routines.setdefault(actor, {})[world["slot"]] = {
                "site": intent["site"], "action": intent["action"], "origin": actions[actor]["id"],
                "through": world["day"] + intent["repeat"]}
        if actor in plans:
            remaining = plans.pop(actor)[1:]
            if remaining:
                plans[actor] = remaining
            continue
        alarms.pop(actor, None)
        if intent.get("plan"):
            plans[actor] = intent["plan"]
        if "after" in intent:
            alarm = {"at": _daylight(t + intent["after"]), "reason": "timer"}
            for key in ("watch", "watch_board"):
                if key in intent:
                    alarm[key] = intent[key]
            alarms[actor] = alarm

    hits = _interruptions(world, events)
    for actor in set(plans) | set(alarms) | set(routines):
        person = world["residents"][actor]
        if not person["alive"]:
            alarms.pop(actor, None)
            plans.pop(actor, None)
            routines.pop(actor, None)
            continue
        if not world.get("provisioned") and person["food"] == 0:
            hits[actor] = {"reason": "hunger"}
        if actor in hits:
            plans.pop(actor, None)
            routines.pop(actor, None)
            if actor in alarms:
                alarms[actor] = {"at": _daylight(t + 1), **hits[actor]}

    # Never skip a morning, noon or night settlement. Insert only requested wakeups.
    boundary = t + next_slots(t % 24)[0][0]
    target = min(boundary, min((a["at"] for a in alarms.values()), default=boundary))
    for actor, alarm in alarms.items():
        if alarm["at"] == target:
            plans.pop(actor, None)
    world["day"], h = target // 24 + 1, target % 24
    if world["day"] > t // 24 + 1:
        for actor, slots in list(routines.items()):
            remaining = {k: v for k, v in slots.items() if v["through"] >= world["day"]}
            if remaining:
                routines[actor] = remaining
            else:
                del routines[actor]
    world["slot"] = next((slot for slot, v in HOURS.items() if v == h), "event")
    if world["slot"] == "event":
        world["hour"] = h
    else:
        world.pop("hour", None)
    if world.get("long_memory", True):
        for ref in world.get("promises", []):
            message = world["messages"][ref]
            due = message["promise"]
            if (due["day"], due["slot"]) == (world["day"], world["slot"]):
                actor = message["actor"]
                plans.pop(actor, None)
                routines.pop(actor, None)
                alarms[actor] = {"at": target, "reason": "promise", "ref": ref}
