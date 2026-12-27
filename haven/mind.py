"""Personal evidence, estimates of other people and selective episodic recall."""

from collections import Counter
from copy import deepcopy
from itertools import chain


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
    last = results[-3:]
    if (not view.get("provisioned") and len(last) == 3 and len({(r["site"], r["action"]) for r in last}) == 1
            and not any("sent" in r for r in last)):
        return "repeated"


def split_review(review):
    pursuit = review.copy()
    return pursuit.pop("goal", ""), pursuit


def _new_bond(world, other):
    return {"name": world["residents"][other]["name"], "trust": 0, "messages": 0, "given": 0, "received": 0}


def _bond(world, actor, other):
    person = world["residents"][actor]
    contacts = person.setdefault("contacts", {})
    bond = contacts.setdefault(other, _new_bond(world, other))
    bond["last_day"] = world["day"]
    return bond


def _trade_contacts(world, actor):
    """Keep the latest private receipt for each deal, so repayment is not another sale."""
    person = world["residents"][actor]
    past = person.get("episodes", []) if world.get("long_memory", True) else []
    trades = {}
    for event in chain(reversed(person.get("memory", [])), reversed(past)):
        if event.get("action") != "exchange" or not event["ok"]:
            continue
        d = event["details"]
        if d["operation"] not in ("accept", "repay"):
            continue
        other = d["buyer"] if actor == d["seller"] else d["seller"]
        receipt = {k: d[k] for k in ("id", "seller", "buyer", "item", "name", "qty", "due", "operation", "status")
                   if k in d}
        trades.setdefault(other, {}).setdefault(d["id"], receipt | {"ref": event["id"], "day": event["day"]})
    result = {}
    for other, receipts in trades.items():
        recent = list(receipts.values())[:2]
        bond = person.get("contacts", {}).get(other) or _new_bond(world, other)
        result[other] = bond | {"trades": len(receipts), "recent_trades": recent,
                                "last_day": max(bond.get("last_day", 0), recent[0]["day"])}
    return result


def _people(event):
    details = event.get("details", {})
    people = {p for p in (event["actor"], event.get("to"), details.get("to"),
                          event.get("provider"), *event.get("parents", [])) if p}
    if event.get("action") == "exchange":
        people.update(details[k] for k in ("seller", "buyer") if details.get(k))
    return people


def receipt(world, actor, ref):
    """A resident can disclose only their own completed physical action."""
    person = world["residents"][actor]
    past = person.get("episodes", []) if world.get("long_memory", True) else []
    for e in chain(person.get("memory", []), reversed(past)):
        if (e["id"] == ref and e["actor"] == actor and e["kind"] == "action" and e["ok"]
                and e["action"] in ("route", "harvest", "give", "take", "put", "handle", "make", "build")):
            return {k: e[k] for k in ("id", "day", "slot", "actor", "site", "action", "details")}


def statement(record):
    """Keep the exact words and attribution, without importing any quoted evidence."""
    if record.get("origin") not in ("speech", "record") or not record.get("text"):
        return None
    previous = record.get("source", record)
    claim = {k: record[k] for k in ("id", "actor", "origin", "text", "day", "hour", "record") if k in record}
    return claim | {"root": previous.get("root", record["id"]), "hops": previous.get("hops", 0)}


def _record_claim(ref, author, key, content, when):
    return {"id": ref, "actor": author, "origin": "record", "record": key, "text": content["text"],
            **{k: when[k] for k in ("day", "hour", "check") if k in when},
            **({"source": content["source"]} if "source" in content else {})}


def _saved_claims(view):
    for field in ("memory", "experiences", "trials", "results", "journal"):
        for item in view.get(field, []):
            if "check" in item:
                yield item["check"]
            if "claim" in item:
                yield item["claim"]


def evidence(view):
    """Only index what reached this resident. A quoted event number grants no access."""
    records = {}
    for key in ("memory", "experiences", "trials", "reminders", "bulletin", "examples"):
        for e in view.get(key, []):
            records[e["id"]] = e
            if "onsite" in e:
                action = e["onsite"]
                witnessed = {k: e[k] for k in ("actor", "day", "hour") if k in e}
                records.setdefault(action["id"], action | witnessed | {"origin": "witness"})
            if "proof" in e:
                proof = e["proof"]
                records.setdefault(proof["id"], proof | {"origin": "receipt", "ok": True})
    for r in view.get("results", []):
        records.setdefault(r["id"], r | {"actor": view["self"]["id"], "origin": "personal", "ok": "reason" not in r})
    for example in [e["learning"]["example"] for e in records.values() if "learning" in e]:
        records.setdefault(example["id"], example)
    if view.get("inquiry"):
        for ref, e in records.items():
            if (e.get("action") == "record" and e["ok"]
                    and e["details"]["operation"] in ("create", "write")):
                d = e["details"]
                records[ref] = _record_claim(ref, e["actor"], d["id"], d, e)
        for key, doc in view.get("commons", {}).items():
            if "version" in doc:
                ref = doc["version"]
                records.setdefault(ref, _record_claim(ref, doc["author"], key, doc, doc))
        for claim in _saved_claims(view):
            records.setdefault(claim["id"], claim)
    return records


def _outcome(event):
    result = {k: event[k] for k in ("action", "site", "ok")}
    if event["ok"]:
        fields = ("operation", "name", "item", "parts", "used", "energy", "qty", "overflow", "lines",
                  "container", "food", "device", "pack", "device_food", "product", "id", "materials",
                  "work", "tool", "aid", "base_energy", "complete", "required")
        details = {k: v for k, v in event.get("details", {}).items() if k in fields}
        if details:
            result["details"] = details
    return result


def example_for(record, actor):
    if record["actor"] == actor or record["origin"] not in ("witness", "personal", "receipt"):
        return
    if record.get("action") not in ("make", "build", "handle", "invoke", "use", "harvest", "route",
                                    "give", "take", "put", "rest"):
        return
    source = {k: record[k] for k in ("id", "actor", "origin", "kind", "day", "hour", "slot") if k in record}
    return source | _outcome(record)


def learning(view, ref, event):
    """Pair a visible example with the learner's independent, settled attempt."""
    record = evidence(view).get(ref) if isinstance(ref, str) else None
    if record and (example := example_for(record, view["self"]["id"])):
        trial = _outcome(event)
        if event.get("reason"):
            trial["reason"] = event["reason"]
        return {"example": example, "trial": trial}


def check(view, intent, event):
    """A resident can compare a claim to a trial without receiving a verdict."""
    claim = statement(evidence(view).get(intent["check"], {}))
    if claim:
        trial = _outcome(event) | {"id": event["id"]}
        if event["reason"]:
            trial["reason"] = event["reason"]
        result = {"claim": claim, "trial": trial}
        if "expect" in intent:
            result["expect"] = intent["expect"]
        return result


def transmission(world, view, ref, audience):
    """Quote one visible source. Keep a chain of IDs without conferring firsthand evidence."""
    if not isinstance(ref, str):
        return None
    actor = view["self"]["id"]
    record = evidence(view).get(ref)
    if not record:
        record = next((n for n in view.get("journal", []) if n["id"] == ref), None)
        if not record:
            return None
        record = record | {"actor": actor, "origin": "judgment"}
    source = {"id": ref, "actor": record["actor"], "origin": record["origin"], "root": ref, "hops": 1}
    if record["origin"] == "speech":
        allowed = world["messages"][ref]["audience"]
        if allowed is not None and (audience is None or not set(audience).issubset(allowed)):
            return None
    if record["origin"] in ("speech", "record"):
        previous = record.get("source", record)
        source.update(root=previous.get("root", ref), hops=previous.get("hops", 0) + 1)
        source["text"] = record["text"]
        if "stance" in record:
            source["stance"] = record["stance"]
    elif record["origin"] == "judgment" and record["actor"] == actor and "note" in record:
        source["text"] = record["note"]
    elif ("action" in record and record["action"] != "exchange"
          and (record.get("kind") == "action" or record["origin"] == "personal")):
        source.update(action=record["action"], site=record["site"], ok=record["ok"])
    else:
        return None
    source["day"] = record["day"]
    return source


def note_source(view, idea):
    """Check links against the writer's evidence before any relationship can change."""
    ref = idea.get("ref")
    if not ref and ("about" in idea or "revises" in idea):
        return None, "missing_evidence"
    source = evidence(view).get(ref) if ref else None
    if ref and not source:
        return None, "unknown_memory"
    other = idea.get("about")
    if "revises" in idea:
        old = next((n for n in view.get("journal", []) if n["id"] == idea["revises"]), None)
        if not old or old.get("replaced_by") or not source or ref == old.get("ref"):
            return source, "invalid_revision"
        if old.get("about") and old["about"] != other:
            return source, "not_involved"
        if (other and old.get("about") == other and source["actor"] == view["self"]["id"]
                and (claim := source.get("check")) and claim["actor"] == other
                and claim["id"] == old.get("claim", {}).get("id", old.get("ref"))):
            return source, None
    if other and (other == view["self"]["id"] or other not in _people(source)
                  or (source.get("ok") is False and source["actor"] != other)):
        return source, "not_involved"
    return source, None


def reflect(world, actor, idea, view):
    person = world["residents"][actor]
    event = {"kind": "reflection", "actor": actor, "site": person["site"], "ok": False}
    source, error = note_source(view, idea)
    if error:
        return event | {"reason": error}
    ref = idea.get("ref")
    other = idea.get("about")
    if other:
        if other not in world["residents"]:
            return event | {"reason": "not_involved"}
        if any(n.get("ref") == ref and n.get("about") == other for n in person.get("journal", [])):
            return event | {"reason": "already_reflected"}
        bond = _bond(world, actor, other)
        bond["trust"] = max(-5, min(5, bond["trust"] + idea.get("trust", 0)))
        bond.update(note=idea["note"], evidence=ref, basis=source["origin"])
        event["trust_now"] = bond["trust"]
    for key in ("goal", "outlook"):
        if key in idea:
            person[key] = idea[key]
    event.update(idea, ok=True)
    if source:
        event["basis"] = source["origin"]
        if world.get("inquiry") and (claim := source.get("check") or statement(source)):
            event["claim"] = claim
    return event


def personal_action(person, record, decision):
    """Keep expectations and unsuccessful attempts out of witness accounts and receipts."""
    private = {k: record[k] for k in ("learning", "check") if k in record}
    if "expect" in decision:
        private["expect"] = decision["expect"]
    if not record["ok"] and isinstance(decision.get("action"), dict):
        action = decision["action"]
        fields = ("operation", "item", "to", "qty", "device", "container", "bed", "name", "materials",
                  "items", "args", "id", "resident", "right", "text", "until", "due", "pack", "tool", "aid")
        attempt = {k: action[k] for k in fields if k in action and k not in record["details"]}
        if attempt:
            private["attempt"] = attempt
    if "pursuit" in person:
        result = {k: record[k] for k in ("id", "day", "hour", "action", "site")}
        result.update(private, food=person["food"], energy=person["energy"])
        if not record["ok"]:
            result["reason"] = record["reason"]
        if record["details"]:
            result["details"] = record["details"]
        person["results"] = (person.get("results", []) + [result])[-6:]
    return record | private


def remember(world, events):
    for e in events:
        kind, actor = e["kind"], e["actor"]
        if kind == "reflection" and e["ok"]:
            journal = world["residents"][actor].setdefault("journal", [])
            if "revises" in e:
                previous = next(n for n in journal if n["id"] == e["revises"])
                previous["replaced_by"] = e["id"]
            note = {k: e[k] for k in ("id", "note", "ref", "about", "basis", "revises", "claim") if k in e}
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
                sender, recipient = _bond(world, actor, other), _bond(world, other, actor)
                if world.get("provisioned"):
                    sender["outgoing"] = sender.get("outgoing", 0) + 1
                    recipient["incoming"] = recipient.get("incoming", 0) + 1
                for bond in (sender, recipient):
                    bond["messages"] += 1
                    bond["last_message"] = e["id"]


def perceive(person, actor, shared, personal):
    """Only retain events delivered to this person. A quotation never imports its subject."""
    recent = []
    for e in chain(shared, personal):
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
    overflow = max(0, len(shared) - 4)
    window = person.get("memory", []) + recent[overflow:]
    if overflow or len(window) > 12:
        person.setdefault("episodes", []).extend(window[:-12] + recent[:overflow])
    person["memory"] = window[-12:]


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


def _method(e, *, legacy=False):
    kind = e["action"]
    args = e.get("details", {}) | e.get("attempt", {})
    op = args.get("operation")
    if not legacy and kind == "use" and op in ("harvest", "route"):
        return op
    if kind in ("handle", "use", "invoke", "exchange", "record", "build"):
        return [kind, op, args.get("name") if kind == "invoke" else None]
    return kind


def feedback(person, actor, hour):
    """Summarize only the resident's own observations. A publication is not an outcome of its story."""
    pursuit = person["pursuit"]
    since = pursuit["day"], pursuit["hour"]
    completed, failed = Counter(), Counter()
    sent = incoming = trades = 0
    latest = person["results"][-1]
    writings = Counter()
    last_text = None
    own_messages = set()
    target = _method(latest)
    conditions = {}
    for e in chain(person.get("episodes", []), person["memory"]):
        if (e["kind"] == "action" and e["actor"] == actor and e["site"] == latest["site"]
                and _method(e) == target):
            device = None
            if e["action"] in ("harvest", "route", "use", "invoke"):
                device = e.get("attempt", {}).get("device", e["details"].get("device"))
            if e["ok"] and e["action"] in ("harvest", "route"):
                device = e["site"] if e["action"] == "harvest" else "switch"
            result = conditions.setdefault((e["hour"], device), Counter())
            result["ok" if e["ok"] else e["reason"]] += 1
        if e["kind"] in ("say", "respond") and e["actor"] == actor:
            own_messages.add(e["id"])
        if (e["day"], e["hour"]) < since:
            continue
        if e["kind"] in ("say", "respond"):
            sent += e["actor"] == actor
            addressed = e.get("to") == actor or e.get("ref", e.get("reply_to")) in own_messages
            incoming += addressed and e["actor"] != actor
            continue
        if e["kind"] != "action":
            continue
        action, details = e["action"], e["details"]
        if action == "exchange" and e["ok"] and details["operation"] == "accept":
            trades += 1
        if e["actor"] != actor:
            continue
        if e["ok"]:
            completed[action] += 1
            if action == "record" and "text" in details:
                last_text = details["text"]
                writings[last_text] += 1
        else:
            failed[e["reason"]] += 1
    feedback = {"since": list(since), "operations": completed, "failures": failed, "sent": sent,
                "addressed_to_me": incoming, "trades": trades}
    if writings:
        feedback["same_as_last_write"] = writings[last_text]
    if any(totals.keys() - {"ok"} for totals in conditions.values()):
        ranked = sorted(conditions.items(), key=lambda row: (row[0][0] == hour, row[1].total()), reverse=True)
        feedback["history"] = {"site": latest["site"], "method": target,
                               "conditions": [{"hour": h, "device": device, "results": totals}
                                              for (h, device), totals in ranked[:6]]}
    return feedback


def _practice(person, actor, recalled, *, legacy=False):
    """Compare an operation with this resident's own history, including contrary outcomes."""
    recent = person.get("results", [])
    if not recent:
        return
    own = [e for e in chain(person.get("episodes", []), person["memory"])
           if e["kind"] == "action" and e["actor"] == actor and (e["action"] != "wait" or "expect" in e)]
    # An uneventful arrival can bring back a prior attempt before the resident tries again.
    latest = recent[-1]
    if latest["action"] == "wait" and "expect" not in latest:
        latest = next((e for e in reversed(own) if e["site"] == person["site"]), None)
        if not latest:
            return

    def parameters(e):
        return e.get("details", {}) | e.get("attempt", {})

    target = _method(latest, legacy=legacy)
    history = [e for e in own if _method(e, legacy=legacy) == target]
    ids = {e["id"] for e in history}
    note = next((n for n in reversed(person.get("journal", []))
                 if n.get("ref") in ids and "replaced_by" not in n), None)
    if note and note not in recalled["journal"]:
        recalled["journal"].append(note)
    params = parameters(latest)

    def similarity(e):
        other = parameters(e)
        matches = sum(k in params and params[k] == other.get(k)
                      for k in ("item", "to", "container", "bed", "device", "name", "id"))
        return matches, e["site"] == latest["site"], e["hour"] == latest["hour"], e["day"], e["hour"]

    others = [e for e in history if e["id"] != latest["id"]]
    examples = []
    for outcome in (True, False):
        sample = max((e for e in others if e["ok"] == outcome), key=similarity, default=None)
        if sample:
            examples.append(sample)
    seen = {e["id"] for e in chain(recent, person["memory"], recalled["experiences"])}
    trials = [e for e in [latest, *examples] if e["id"] not in seen]
    if not examples and not trials:
        return
    successes = sum(e["ok"] for e in history)
    recalled["practice"] = {"latest": latest["id"], "successes": successes, "failures": len(history) - successes,
                            "examples": [e["id"] for e in examples]}
    if trials:
        recalled["trials"] = trials


def _examples(person, actor, recalled):
    """Recover distinct methods from old observations without displacing personal trials."""
    def method(e):
        d = e.get("details", {})
        return (e["action"], e["site"], e["ok"], d.get("operation"), d.get("name"), d.get("qty"),
                d.get("energy"), tuple(sorted(d.get("parts", {}).items())), tuple(d.get("lines", [])))

    visible = evidence({"self": {"id": actor}, "memory": person.get("memory", []),
                        "results": person.get("results", []), **recalled})
    shown = {method(e) for e in visible.values() if example_for(e, actor)}
    recent = {e["action"] for e in person.get("results", [])[-3:]}
    candidates = {}
    for record in reversed(evidence({"memory": person.get("episodes", [])}).values()):
        score = (record.get("action") in recent, record.get("site") == person["site"])
        if not any(score) or record["id"] in visible or not (example := example_for(record, actor)):
            continue
        key = method(example)
        if key not in shown and (key not in candidates or score > candidates[key][0]):
            candidates[key] = score, example
    if candidates:
        ranked = sorted(candidates.values(), key=lambda pair: pair[0], reverse=True)
        recalled["examples"] = [example for _, example in ranked[:2]]


def recall(world, actor, nearby, *, legacy=False):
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
    wake = world.get("alarms", {}).get(actor, {})
    if wake.get("reason") == "board" and not any(e["id"] == wake["ref"] for e in memory + result.get("bulletin", [])):
        result.setdefault("bulletin", []).extend(_bulletin(world, wake["ref"]))
    if "bulletin" in result:
        relevant.update(e["actor"] for e in result["bulletin"])
    if world.get("long_memory", True):
        due = [e for e in person.get("reminders", []) if 0 <= e["promise"]["day"] - world["day"] <= 1]
        due.sort(key=lambda e: (e["actor"] != actor, e["promise"]["day"]))
        if due:
            result["reminders"] = due[:5]
            relevant.update(e["actor"] for e in due[:5])
        journal = person.get("journal", [])
        query = person.get("recall", "").strip().casefold()
        if query:
            result["recall"] = person["recall"]
        earlier = [n for n in journal[:-2] if "replaced_by" not in n and n.get("about") in relevant]
        if query:
            hits = [n for n in journal[:-2] if query == n["id"].casefold() or query in n["note"].casefold()
                    or query.upper() == n.get("claim", {}).get("id")]
            earlier = [n for n in earlier if n not in hits] + hits
        notes = earlier[-2:] + journal[-2:]
        result["journal"] = notes
        linked = {n.get("ref") for n in notes}
        if pursuit:
            linked.add(pursuit.get("ref"))
        seen = {e["id"] for e in memory + due[:5] + person.get("results", []) + result.get("bulletin", [])}
        topics = {e["action"] for e in memory if e.get("action") not in (None, "wait")}

        def matches(e, ids):
            if not query:
                return False
            if query.startswith("e") and query[1:].isdigit():
                return query.upper() in ids
            return (query.upper() in _people(e) or query in world["residents"][e["actor"]]["name"].casefold()
                    or query in e.get("check", {}).get("text", "").casefold()
                    or query in e.get("source", {}).get("text", "").casefold()
                    or any(query in e.get(k, "").casefold() for k in ("text", "action", "site", "reason", "expect"))
                    or any(query in str(fields.get(k, "")).casefold()
                           for fields in (e.get("details", {}), e.get("attempt", {}))
                           for k in ("name", "operation", "item")))

        def rank(e):
            people = _people(e) - {actor}
            ids = {e["id"]} | {e[k]["id"] for k in ("onsite", "proof") if k in e}
            if "learning" in e:
                ids.add(e["learning"]["example"]["id"])
            if "check" in e:
                ids.add(e["check"]["id"])
            exchange = e.get("action") in ("give", "handle") and actor in _people(e) and e.get("ok", False)
            return (matches(e, ids), bool(ids & linked), bool(people & focus), exchange, bool(people & here),
                    bool(people & relevant), e.get("site") == person["site"], e.get("action") in topics)

        past = []
        for e in reversed(person.get("episodes", [])):
            if e["id"] in seen or e["kind"] == "reflection":
                continue
            seen.add(e["id"])
            score = rank(e)
            if not any(score[:2]) and (e["kind"] == "night" or e.get("action") in ("wait", "rest")):
                continue
            if (any(score) or e.get("channel") == "direct" or e["kind"] in ("birth", "death")
                    or (e["kind"] == "action" and e["actor"] == actor)):
                past.append((score, e))
        past.sort(key=lambda pair: pair[0], reverse=True)
        recalled = [e for _, e in past[:3]]
        if pursuit and len(recalled) == 3 and all(e["origin"] == "speech" for e in recalled):
            fact = next((e for _, e in past if e["origin"] in ("personal", "witness")), None)
            if fact:
                recalled[-1] = fact
        result["experiences"] = recalled
        relevant.update(e["actor"] for e in recalled)
        _practice(person, actor, result, legacy=legacy)
        if world.get("learning"):
            _examples(person, actor, result)
    if world.get("relationships", True):
        partners = _trade_contacts(world, actor)
        contacts = contacts | partners
        relevant.update(partners)
        if world.get("provisioned"):
            relevant.update(rid for rid, c in contacts.items() if c.get("messages"))
        ranked = sorted(contacts.keys() & relevant, key=lambda rid: (rid in focus, rid in here,
                        contacts[rid]["last_day"], abs(contacts[rid]["trust"]), rid), reverse=True)
        result["contacts"] = {rid: contacts[rid] for rid in ranked[:6]}
    return deepcopy(result)


def audit(view):
    """Exact identifiers supplied to the model. Never regenerate these from a later snapshot."""
    result = {"nearby": list(view["nearby"])}
    for field in ("memory", "experiences", "trials", "reminders", "journal", "bulletin", "results", "examples"):
        if view.get(field):
            result[field] = [e["id"] for e in view[field]]
    linked = [e["learning"]["example"]["id"] for key in ("memory", "experiences", "trials", "results")
              for e in view.get(key, []) if "learning" in e]
    if linked:
        result["examples"] = list(dict.fromkeys(result.get("examples", []) + linked))
    if versions := [d["version"] for d in view.get("commons", {}).values() if "version" in d]:
        result["records"] = versions
    if claims := list(dict.fromkeys(c["id"] for c in _saved_claims(view))):
        result["claims"] = claims
    if "practice" in view:
        result["practice"] = view["practice"]
    if "feedback" in view:
        result["feedback"] = view["feedback"]
    for field in ("onsite", "proof"):
        ids = [e[field]["id"] for key in ("memory", "experiences", "reminders", "bulletin")
               for e in view.get(key, []) if field in e]
        if ids:
            result[field] = list(dict.fromkeys(ids))
    if view.get("contacts"):
        result["contacts"] = {
            rid: {k: v for k, v in bond.items() if k not in ("name", "note")}
            for rid, bond in view["contacts"].items()
        }
    if "wake" in view:
        result["wake"] = view["wake"]["reason"]
    if "lookup" in view:
        result["lookup"] = view["lookup"]
    if "recall" in view:
        result["recall"] = view["recall"]
    if "outcome" in view:
        result["outcome"] = view["outcome"]
    return result
