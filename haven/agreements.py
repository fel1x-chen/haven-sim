"""Compare voluntary, dated statements with settlements. Never execute a statement."""


from .timing import HOURS


def when(promise):
    return promise["day"], HOURS[promise["slot"]]


def _action_matches(expected, actual):
    if (expected.get("type") == actual.get("type") == "use"
            and expected.get("operation") == actual.get("operation") == "route"):
        return (actual.get("device") == expected.get("device")
                and sorted(actual["args"]["lines"]) == sorted(expected["args"]["lines"]))
    return expected == actual


def settle(world, events, decisions, day, hour):
    pending = world.setdefault("promises", [])
    outcomes = []
    actions = {e["actor"]: e for e in events if e["kind"] == "action"}
    messages = world["messages"]
    for ref in pending.copy():
        statement = messages[ref]
        actor, expected = statement["actor"], statement["promise"]
        event = actions.get(actor)
        if when(expected) == (day, hour):
            if not event:
                status = "absent"
            else:
                actual = decisions[actor]
                if actual["site"] == expected["site"] and _action_matches(expected["action"], actual["action"]):
                    status = "fulfilled" if event["ok"] else "failed"
                elif actual["action"]["type"] == "wait":
                    status = "absent"
                else:
                    status = "different"
            outcomes.append({"ref": ref, "actor": actor, "status": status, "event": event and event["id"]})
        elif not world["residents"][actor]["alive"]:
            death = next(e for e in events if e["kind"] == "death" and e["actor"] == actor)
            outcomes.append({"ref": ref, "actor": actor, "status": "expired", "event": death["id"]})
        else:
            continue
        pending.remove(ref)
    for e in events:
        if e["kind"] not in ("say", "respond"):
            continue
        if "promise" in e:
            if world["residents"][e["actor"]]["alive"]:
                pending.append(e["id"])
            else:
                death = next(d for d in events if d["kind"] == "death" and d["actor"] == e["actor"])
                outcomes.append({"ref": e["id"], "actor": e["actor"], "status": "expired", "event": death["id"]})
        if e.get("stance") == "withdraw" and e["ref"] in pending and messages[e["ref"]]["actor"] == e["actor"]:
            pending.remove(e["ref"])
            outcomes.append({"ref": e["ref"], "actor": e["actor"], "status": "withdrawn", "event": e["id"]})
    # Expiry on death is observer knowledge. Recipients may still expect the person to turn up.
    withdrawn = {o["ref"] for o in outcomes if o["status"] == "withdrawn"}
    for person in world["residents"].values():
        if "reminders" in person:
            person["reminders"] = [e for e in person["reminders"]
                                   if when(e["promise"]) > (day, hour) and e["id"] not in withdrawn]
    return outcomes
