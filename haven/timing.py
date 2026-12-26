"""Decision deadlines and interruptions, independent of meal and production times."""

from .population import active_ids


HOURS = {"am": 6, "pm": 12, "night": 20}


def hour(world):
    return world["hour"] if world["slot"] == "event" else HOURS[world["slot"]]


def now(world):
    return (world["day"] - 1) * 24 + hour(world)


def _daylight(t):
    day, h = divmod(t, 24)
    if h > 20:
        return (day + 1) * 24 + 6
    return day * 24 + max(6, h)


def due(world):
    alarms = world.get("alarms", {})
    t = now(world)
    return [rid for rid in active_ids(world) if
            (alarms[rid]["at"] <= t if rid in alarms else world["slot"] != "event")]


def released(world, project):
    """The new tool is available before morning observations, including for its requesters."""
    for actor in project.get("requesters", {}):
        world.get("plans", {}).pop(actor, None)
        if actor in world.get("alarms", {}):
            world["alarms"][actor] = {"at": now(world), "reason": "released", "tool": project["spec"]["name"]}


def _interruptions(world, events):
    hits = {}
    for e in events:
        actor = e["actor"]
        if e.get("ok") is False and e["kind"] != "reflection":
            hits[actor] = "failed"
        if e.get("channel") == "direct":
            hits[e["to"]] = "direct"
        if e["kind"] == "respond" or "reply_to" in e:
            parent = world["messages"][e.get("ref") or e["reply_to"]]
            audience = world["messages"][e["id"]]["audience"]
            if parent["actor"] != actor and (audience is None or parent["actor"] in audience):
                hits[parent["actor"]] = "reply"
        if e["kind"] == "birth":
            hits.update(dict.fromkeys(e["parents"], "birth"))
        if e["kind"] == "action" and e["ok"] and e["details"].get("to"):
            hits[e["details"]["to"]] = "delivery"
        if e.get("action") == "invoke" and e["ok"]:
            for rid, alarm in world.get("alarms", {}).items():
                if rid != actor and alarm.get("watch") == e["details"]["name"]:
                    hits[rid] = "tool_changed"
    return hits


def advance(world, decisions, events):
    t = now(world)
    alarms = world.setdefault("alarms", {})
    plans = world.setdefault("plans", {})
    for actor, intent in decisions.items():
        alarms.pop(actor, None)
        steps = plans.pop(actor)[1:] if actor in plans else intent.get("plan", [])
        if steps:
            plans[actor] = steps
        elif "after" in intent:
            alarm = {"at": _daylight(t + intent["after"]), "reason": "timer"}
            if "watch" in intent:
                alarm["watch"] = intent["watch"]
            alarms[actor] = alarm

    hits = _interruptions(world, events)
    for actor in set(plans) | set(alarms):
        person = world["residents"][actor]
        if not person["alive"]:
            alarms.pop(actor, None)
            plans.pop(actor, None)
            continue
        if person["food"] == 0:
            hits[actor] = "hunger"
        if actor in hits:
            plans.pop(actor, None)
            if actor in alarms:
                alarms[actor] = {"at": _daylight(t + 1), "reason": hits[actor]}

    # Never skip a morning, noon or night settlement. Insert only requested wakeups.
    boundary = next((t - t % 24 + h for h in HOURS.values() if h > t % 24), t - t % 24 + 30)
    target = min(boundary, min((a["at"] for a in alarms.values()), default=boundary))
    world["day"], h = target // 24 + 1, target % 24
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
                alarms[actor] = {"at": target, "reason": "promise", "ref": ref}
