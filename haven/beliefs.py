"""Resident-authored forecasts, scored only against the resident's own observations."""

from copy import deepcopy
from itertools import chain

from . import timing


PREDICTIONS = ("success", "failure", "contact", "silence", "deal", "no_deal")
VERDICTS = ("keep", "revise", "drop", "unsure")


def operation(event):
    args = event.get("details", {}) | event.get("attempt", {})
    kind = event["action"]
    if kind == "use" and args.get("operation") in ("harvest", "route"):
        kind = args["operation"]
    device = args.get("device") if kind in ("harvest", "route", "use", "invoke") else None
    if event["ok"] and kind in ("harvest", "route"):
        device = event["site"] if kind == "harvest" else "switch"
    return kind, device


def _moment(event):
    return (event["day"] - 1) * 24 + event["hour"]


def _observations(person, actor):
    """Index private opportunities and incoming events. A published story supplies neither contact nor trade."""
    trials, contacts, deals = [], [], []
    events = list(chain(person.get("episodes", []), person.get("memory", [])))
    sent = {e["id"] for e in events if e["actor"] == actor and e["kind"] in ("say", "respond")}
    for e in events:
        if e["kind"] in ("say", "respond"):
            if e["actor"] == actor:
                trials.append((_moment(e), e, "message", None))
            elif e.get("to") == actor or e.get("ref", e.get("reply_to")) in sent:
                contacts.append((_moment(e), e["id"], e["actor"]))
        elif e["kind"] == "action":
            if e["actor"] == actor:
                trials.append((_moment(e), e, *operation(e)))
            d = e["details"]
            if e["action"] == "exchange" and e["ok"] and d["operation"] == "accept":
                other = d["buyer"] if d["seller"] == actor else d["seller"]
                deals.append((_moment(e), e["id"], other))
    return trials, sorted(contacts), deals


def _compare(rule, now, trials, contacts, deals):
    predicted = rule["predict"]
    positive = predicted in ("success", "contact", "deal")
    immediate = predicted in ("success", "failure")
    signals = contacts if predicted in ("contact", "silence") else deals
    if "who" in rule:
        signals = [s for s in signals if s[2] == rule["who"]]
    start = (rule["day"] - 1) * 24 + rule["hour_created"]
    counts = {"prior": [0, 0], "since": [0, 0]}
    examples = {}
    until = -1
    cursor = 0
    for at, event, kind, device in trials:
        if (kind != rule["on"] or at < until or ("site" in rule and rule["site"] != event["site"])
                or ("hour" in rule and rule["hour"] != event["hour"])
                or ("device" in rule and rule["device"] != device)):
            continue
        sample = {"id": event["id"], "day": event["day"], "hour": event["hour"], "site": event["site"]}
        if immediate:
            seen = event["ok"]
            sample["result"] = "ok" if seen else event["reason"]
            if device:
                sample["device"] = device
        else:
            # Compare only subsequent signals in (at, at + 24]. One signal cannot count twice.
            if at < start <= at + 24:
                continue
            until = at + 24
            while cursor < len(signals) and signals[cursor][0] <= at:
                cursor += 1
            seen = cursor < len(signals) and signals[cursor][0] <= until
            if seen:
                _, sample["signal"], sample["from_or_with"] = signals[cursor]
            elif now <= until:
                examples["pending"] = sample
                continue
            else:
                sample["result"] = "not_observed"
        match = seen == positive
        counts["prior" if at < start else "since"][0 if match else 1] += 1
        examples["last_match" if match else "last_miss"] = sample
    return counts | examples


def visible(world, actor):
    person = world["residents"][actor]
    book = person.get("beliefs", {})
    live = [(key, rule) for key, rule in book.items() if "closed" not in rule]
    if not live:
        return {}
    query = person.get("recall", "").strip().casefold()
    now = timing.now(world)
    observations = _observations(person, actor)
    ranked = []
    for key, rule in live:
        evidence = _compare(rule, now, *observations)
        match = bool(query and (query == key.casefold() or query in rule["idea"].casefold()))
        fresh = sum(evidence["since"]) > rule.get("reviewed", 0)
        relevant = (rule.get("hour", timing.hour(world)) == timing.hour(world)
                    and rule.get("site", person["site"]) == person["site"])
        score = match, fresh, relevant, rule["day"], rule["hour_created"]
        entry = rule | evidence
        if "previous" in rule:
            entry["previous_idea"] = book[rule["previous"]]["idea"]
        ranked.append((score, key, entry))
    ranked.sort(key=lambda row: row[0], reverse=True)
    return {key: deepcopy(entry) for _, key, entry in ranked[:3]}


def register(person, intent, event, view):
    """A decision precedes settlement. The action ID anchors a version, not proof of its assertion."""
    book = person.setdefault("beliefs", {})
    change = {"anchor": event["id"], "day": view["day"], "hour": view["hour"]}
    review = intent.get("reconsider")
    if review:
        key = review["id"]
        previous = view["beliefs"][key]
        change["reconsider"] = deepcopy(review)
        change["evidence"] = {k: v for k, v in previous.items()
                              if k in ("prior", "since", "last_match", "last_miss", "pending")}
        entry = book[key]
        entry["reviewed"] = sum(previous["since"])
        entry["last_review"] = review | {"at": event["id"]}
        if review["verdict"] in ("revise", "drop"):
            entry["closed"] = event["id"]
    if "hypothesis" in intent:
        rule = intent["hypothesis"] | {"day": view["day"], "hour_created": view["hour"]}
        if review and review["verdict"] == "revise":
            rule["previous"] = review["id"]
        book[event["id"]] = rule
        change["hypothesis"] = rule.copy()
    return change
