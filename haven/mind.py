"""Personal evidence, estimates of other people and bounded episodic recall."""

from copy import deepcopy

from . import timing


def review_reason(view):
    """Revisit an aim at a decision, never advance the clock or pick an action."""
    if "pursuit" not in view:
        return "start"
    current = view["pursuit"]
    if current.get("rethink"):
        return "requested"
    if view["day"] >= current["review_day"]:
        return "scheduled"
    results = [r for r in view["results"] if (r["day"], r["hour"]) >= (current["day"], current["hour"])]
    if len(results) >= 2 and all("reason" in r for r in results[-2:]):
        return "failed"
    if len(results) >= 3 and len({(r["site"], r["action"]) for r in results[-3:]}) == 1:
        return "repeated"


def split_review(review):
    pursuit = review.copy()
    return pursuit.pop("goal", ""), pursuit


def _bond(world, actor, other):
    person = world["residents"][actor]
    contacts = person.setdefault("contacts", {})
    bond = contacts.setdefault(other, {"name": world["residents"][other]["name"], "trust": 0,
                                       "messages": 0, "given": 0, "received": 0})
    bond["last_day"] = world["day"]
    return bond


def _people(event):
    return {p for p in (event["actor"], event.get("to"), event.get("details", {}).get("to"),
                        event.get("provider"), *event.get("parents", [])) if p}


def reflect(world, actor, idea, view):
    person = world["residents"][actor]
    event = {"kind": "reflection", "actor": actor, "site": person["site"], "ok": False}
    ref = idea.get("ref")
    if not ref and ("about" in idea or "revises" in idea):
        return event | {"reason": "missing_evidence"}
    source = next((e for key in ("memory", "experiences", "reminders", "bulletin")
                   for e in view.get(key, []) if e["id"] == ref), None)
    if ref and not source:
        result = next((r for r in view.get("results", []) if r["id"] == ref), None)
        if result:
            source = result | {"actor": actor, "origin": "personal", "ok": "reason" not in result}
    if ref and not source:
        return event | {"reason": "unknown_memory"}
    other = idea.get("about")
    if "revises" in idea:
        old = next((n for n in view.get("journal", []) if n["id"] == idea["revises"]), None)
        if not old or old.get("replaced_by") or not source or ref == old.get("ref"):
            return event | {"reason": "invalid_revision"}
        if old.get("about") and old["about"] != other:
            return event | {"reason": "not_involved"}
    if other:
        if (not source or source.get("ok") is False or other not in _people(source) or other == actor
                or other not in world["residents"]):
            return event | {"reason": "not_involved"}
        if any(n.get("ref") == ref and n.get("about") == other for n in person.get("journal", [])):
            return event | {"reason": "already_reflected"}
        bond = _bond(world, actor, other)
        bond["trust"] = max(-5, min(5, bond["trust"] + idea.get("trust", 0)))
        bond.update(note=idea["note"], evidence=ref)
        event["trust_now"] = bond["trust"]
    for key in ("goal", "outlook"):
        if key in idea:
            person[key] = idea[key]
    event.update(idea, ok=True)
    if source:
        event["basis"] = source["origin"] if "origin" in source else source["kind"]
    return event


def remember(world, events):
    for e in events:
        kind, actor = e["kind"], e["actor"]
        if kind == "action":
            person = world["residents"][actor]
            if "pursuit" in person:
                result = {k: e[k] for k in ("id", "action", "site")}
                result.update(day=world["day"], hour=timing.hour(world),
                              food=person["food"], energy=person["energy"])
                if not e["ok"]:
                    result["reason"] = e["reason"]
                    if e["reason"] == "unknown_operation":
                        result["details"] = e["details"]
                elif e["details"]:
                    result["details"] = {k: e["details"][k] for k in
                                         ("qty", "overflow", "to", "operation", "item", "name", "lines")
                                         if k in e["details"]}
                person["results"] = (person.get("results", []) + [result])[-6:]
        if kind == "reflection" and e["ok"]:
            journal = world["residents"][actor].setdefault("journal", [])
            if "revises" in e:
                previous = next(n for n in journal if n["id"] == e["revises"])
                previous["replaced_by"] = e["id"]
            note = {k: e[k] for k in ("id", "note", "ref", "about", "basis", "revises") if k in e}
            journal.append({"day": world["day"], **note})
        if kind == "action" and e["ok"] and e["details"].get("to"):
            details = e["details"]
            other = details["to"]
            amount = details["qty"] if e["action"] == "give" else details["food"]
            sender, receiver = _bond(world, actor, other), _bond(world, other, actor)
            sender["given"] += amount
            receiver["received"] += amount
            sender["last_delivery"] = receiver["last_delivery"] = e["id"]
        if kind in ("say", "respond"):
            ref = e.get("ref") or e.get("reply_to")
            other = e.get("to") or (world["messages"][ref]["actor"] if ref else None)
            audience = world["messages"][e["id"]]["audience"]
            speaker = world["residents"][actor]
            if "pursuit" in speaker:
                result = speaker["results"][-1]
                result["sent"] = e.get("channel", "respond")
                if other:
                    result["addressed"] = other
                if e.get("channel") == "local":
                    result["local_others"] = len(audience) - 1
            if e.get("channel") == "local":
                for listener in audience:
                    if actor != listener:
                        bond = _bond(world, listener, actor)
                        bond["heard"] = bond.get("heard", 0) + 1
                        bond["last_heard"] = e["id"]
            if other and other != actor and (audience is None or other in audience):
                for bond in (_bond(world, actor, other), _bond(world, other, actor)):
                    bond["messages"] += 1
                    bond["last_message"] = e["id"]


def perceive(person, actor, events):
    """Only retain events delivered to this person. A quotation never imports its subject."""
    recent = []
    for e in events:
        if e["kind"] in ("say", "respond"):
            origin = "speech"
        elif e["kind"] == "reflection":
            origin = "judgment"
        else:
            origin = "personal" if actor in _people(e) else "witness"
        item = e | {"origin": origin}
        recent.append(item)
        if "promise" in e:
            person.setdefault("reminders", []).append(item)
        if (e["kind"] in ("birth", "death") or e.get("action") in ("give", "handle", "invoke", "make")
                or e.get("channel") in ("direct", "local") or "promise" in e or "suggested" in e
                or e["kind"] == "respond" or e.get("ok") is False
                or (e.get("action") in ("route", "harvest", "take", "put") and actor == e["actor"])):
            person.setdefault("episodes", []).append(item)
    episodes = person.get("episodes", [])
    if len(episodes) > 64:
        # Reserve part of long-term recall for firsthand exchanges and life events.
        salient = [e for e in episodes[:-48] if e["kind"] in ("birth", "death") or "promise" in e
                    or e.get("channel") == "direct"
                    or (actor in _people(e) and e.get("action") in ("give", "handle", "invoke"))]
        person["episodes"] = salient[-16:] + episodes[-48:]
    person["memory"] = (person.get("memory", []) + recent)[-12:]


def _bulletin(world, query):
    """Public messages remain readable after their author has died."""
    query = query.casefold().strip()
    by_id = query.startswith("e") and query[1:].isdigit()
    results = []
    for ref, message in reversed(world["messages"].items()):
        if message["audience"] is not None:
            continue
        author = world["residents"][message["actor"]]["name"]
        if by_id and query != ref.casefold():
            continue
        if not by_id and query != message["actor"].casefold() and query not in (author + " " + message["text"]).casefold():
            continue
        item = {k: v for k, v in message.items() if k not in ("site", "audience")}
        results.append(item | {"id": ref, "origin": "speech", "speaker": author})
        if len(results) == 4:
            break
    return results


def recall(world, actor, nearby):
    person = world["residents"][actor]
    contacts = person.get("contacts", {})
    memory = person.get("memory", [])
    here = set(nearby)
    pursuit = person.get("pursuit", {})
    focus = set()
    if pursuit and world.get("relationships", True):
        text = (person["goal"] + " " + pursuit.get("assessment", "")).casefold()
        focus = {rid for rid, bond in contacts.items() if rid.casefold() in text or bond["name"].casefold() in text}
    relevant = here | focus | {e["actor"] for e in memory}
    result = {}
    if "lookup" in person:
        result["lookup"] = person["lookup"]
        result["bulletin"] = _bulletin(world, person["lookup"])
        relevant.update(e["actor"] for e in result["bulletin"])
    if world.get("long_memory", True):
        due = [e for e in person.get("reminders", []) if 0 <= e["promise"]["day"] - world["day"] <= 1]
        due.sort(key=lambda e: (e["actor"] != actor, e["promise"]["day"]))
        if due:
            result["reminders"] = due[:5]
            relevant.update(e["actor"] for e in due[:5])
        journal = person.get("journal", [])
        earlier = [n for n in journal[:-4] if n.get("about") in relevant and "replaced_by" not in n]
        notes = earlier[-2:] + journal[-4:]
        result["journal"] = notes
        linked = {n.get("ref") for n in notes}
        if pursuit:
            linked.add(pursuit.get("ref"))
        seen = {e["id"] for e in memory + due}
        topics = {e["action"] for e in memory if e.get("action") not in (None, "wait")}

        def rank(e):
            people = _people(e) - {actor}
            exchange = e.get("action") in ("give", "handle") and actor in _people(e)
            return (e["id"] in linked, bool(people & focus), bool(people & here), bool(people & relevant),
                    exchange, e.get("site") == person["site"],
                    e.get("action") in topics, e["day"], int(e["id"][1:]))

        past = (e for e in person.get("episodes", []) if e["id"] not in seen)
        ranked = sorted(past, key=rank, reverse=True)
        recalled = ranked[:3]
        if pursuit and len(recalled) == 3 and all(e["origin"] == "speech" for e in recalled):
            # Keep one firsthand result alongside a stream of claims.
            fact = next((e for e in ranked if e["origin"] in ("personal", "witness")), None)
            if fact:
                recalled[-1] = fact
        result["experiences"] = recalled
    if world.get("relationships", True):
        ranked = sorted(contacts, key=lambda rid: (rid in focus, rid in relevant, contacts[rid]["last_day"],
                                                  abs(contacts[rid]["trust"])), reverse=True)
        result["contacts"] = {rid: contacts[rid] for rid in ranked[:6]}
    return deepcopy(result)


def audit(view):
    """Exact identifiers supplied to the model. Never regenerate these from a later snapshot."""
    result = {"nearby": list(view["nearby"])}
    for field in ("memory", "experiences", "reminders", "journal", "bulletin", "results"):
        if view.get(field):
            result[field] = [e["id"] for e in view[field]]
    if view.get("contacts"):
        result["contacts"] = {
            rid: {k: v for k, v in bond.items() if k not in ("name", "note")}
            for rid, bond in view["contacts"].items()
        }
    if "wake" in view:
        result["wake"] = view["wake"]["reason"]
    if "lookup" in view:
        result["lookup"] = view["lookup"]
    if "outcome" in view:
        result["outcome"] = view["outcome"]
    return result
