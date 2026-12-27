"""Public records with individually delegated editing and withdrawal rights."""

from copy import deepcopy
import re

from . import mind, objects, timing
from .population import active_ids
from .rules import _require, _text


_FIELDS = {
    "create": {"name", "text"},
    "write": {"id", "text"},
    "grant": {"id", "resident", "right"},
    "revoke": {"id", "resident", "right"},
    "transfer": {"id", "resident"},
    "deposit": {"id", "qty"},
    "withdraw": {"id", "qty"},
}


def validate(action):
    op = action.get("operation")
    _require(isinstance(op, str) and op in _FIELDS, "unknown_operation")
    _require(action.keys() - {"source"} == _FIELDS[op] | {"type", "operation"}, "invalid_arguments")
    if "source" in action:
        _require(op in ("create", "write") and _text(action["source"], 64)
                 and re.fullmatch(r"E[0-9]+", action["source"]), "invalid_source")
    if op == "create":
        _require(_text(action["name"], 48) and re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]*", action["name"]),
                 "invalid_record_name")
    else:
        _require(_text(action["id"], 64), "invalid_record_id")
    if "text" in action:
        _require(_text(action["text"], 240), "invalid_text")
    if "resident" in action:
        _require(_text(action["resident"], 64), "invalid_resident")
    if "right" in action:
        _require(action["right"] in ("write", "withdraw"), "invalid_grant")
    if "qty" in action:
        _require(type(action["qty"]) is int and 1 <= action["qty"] <= 12, "invalid_goods")


def visible(world, actor, *, distinct=False):
    records = world.get("commons", {})
    here = world["residents"][actor]["site"]
    recent = list(records)[-3:]
    shown = {key: r for key, r in records.items()
             if key in recent or r["site"] == here or actor == r["owner"] or actor in r["rights"]}
    if world.get("provisioned") and world.get("inquiry") and len(shown) > 6:
        query = world["residents"][actor].get("lookup", "").strip().casefold()

        def priority(key):
            r = shown[key]
            exact = query in (key.casefold(), r["version"].casefold())
            match = query in r["name"].casefold() or query in r["text"].casefold()
            return exact, match, int(r["version"][1:])

        ranked = sorted(shown, key=priority, reverse=True)
        if distinct:
            first, repeated = {}, []
            for key in ranked:
                text = shown[key]["text"]
                if text in first:
                    repeated.append(key)
                else:
                    first[text] = key
                    if len(first) == 6:
                        break
            ranked = [*first.values(), *repeated]
        return {key: deepcopy(shown[key]) for key in ranked[:6]}
    return deepcopy(shown)


def publish(world, event, view, source):
    """Bind the settled text to its event and cite only the author's pre-round evidence."""
    details = event["details"]
    record = world["commons"][details["id"]]
    if "version" in record:
        details["previous"] = record["version"]
    record.update(version=event["id"], day=world["day"], hour=timing.hour(world))
    # Literal overlap is observable even when the author gave no attribution.
    record.pop("also_in", None)
    overlaps = [r["version"] for key, r in view.get("commons", {}).items()
                if key != details["id"] and "version" in r and details["text"] in r["text"]]
    if overlaps:
        record["also_in"] = details["also_in"] = overlaps
    record.pop("source", None)
    record.pop("source_unavailable", None)
    if source is not None:
        citation = mind.transmission(world, view, source, None)
        if citation and citation["origin"] not in ("judgment", "receipt"):
            record["source"] = citation
            details["source"] = deepcopy(citation)
        else:
            record["source_unavailable"] = details["source_unavailable"] = True


def _can_withdraw(record):
    return record["owner"] is not None or any("withdraw" in grants for grants in record["rights"].values())


def retire(world, events):
    """Leave surviving grants intact. Unclaimed stores remain at the record's site."""
    dead = {e["actor"] for e in events if e["kind"] == "death"}
    if not dead:
        return
    for key, record in world.get("commons", {}).items():
        if record["owner"] in dead:
            record["owner"] = None
        for actor in dead:
            record["rights"].pop(actor, None)
        if record["food"] and not _can_withdraw(record):
            estate = "estate:" + key
            world["stores"][estate] = record["food"]
            world["store_sites"][estate] = record["site"]
            record["food"] = 0


def apply(world, actor, action, changed, carried):
    validate(action)
    person = world["residents"][actor]
    op = action["operation"]
    if op == "create":
        records = world.setdefault("commons", {})
        key = f"C{len(records) + 1}"
        record = {"owner": actor, "author": actor, "site": person["site"], "name": action["name"],
                  "text": action["text"], "rights": {}, "food": 0}
    else:
        key = action["id"]
        records = world.get("commons", {})
        _require(key in records, "missing_record")
        _require(key not in changed, "record_busy")
        record = records[key]
        _require(record["site"] == person["site"], "wrong_site")
        rights = record["rights"]
        _require(actor == record["owner"] or op == "deposit" or op in rights.get(actor, ()), "not_authorized")
        if op == "write":
            record.update(author=actor, text=action["text"])
        elif op in ("grant", "revoke", "transfer"):
            target = action["resident"]
            _require(target != actor and target in active_ids(world), "invalid_resident")
            if op == "transfer":
                record["owner"] = target
                rights.pop(target, None)
            elif op == "grant":
                _require(action["right"] not in rights.get(target, ()), "already_granted")
                rights.setdefault(target, []).append(action["right"])
            else:
                _require(action["right"] in rights.get(target, ()), "missing_grant")
                rights[target].remove(action["right"])
                if not rights[target]:
                    del rights[target]
        elif op == "deposit":
            qty = action["qty"]
            _require(_can_withdraw(record), "reserve_closed")
            _require(min(carried[actor], person["food"]) >= qty, "insufficient_food")
            _require(record["food"] + qty <= 12, "reserve_full")
            person["food"] -= qty
            carried[actor] -= qty
            record["food"] += qty
        else:
            qty = action["qty"]
            _require(record["food"] >= qty, "insufficient_stock")
            objects.check_food(world, person["food"] + qty)
            record["food"] -= qty
            person["food"] += qty
    changed.add(key)
    records.pop(key, None)
    records[key] = record
    return {k: v for k, v in action.items() if k not in ("type", "source")} | {"id": key, "food": record["food"]}
