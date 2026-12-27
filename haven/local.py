"""Constrain a local decoder to the wire format. Settlement stays in the engine."""

from . import mind


def _object(required, **optional):
    return {"type": "object", "properties": required | optional,
            "required": list(required), "additionalProperties": False}


def _review(payload):
    text = {"type": "string", "minLength": 1, "maxLength": 240}
    days = {"type": "integer", "minimum": 1, "maximum": 30}
    aims = {"goal": text, "test": text}
    values = {"interest": text, "tradeoff": text}
    if "evidence_ids" not in payload:
        return {"anyOf": [_object(values | goal | {"days": days}) for goal in (aims, {})]}
    trait = _object({"name": {"enum": list(payload["self"]["temperament"])},
                     "value": {"type": "integer", "minimum": 1, "maximum": 10}})
    common = {"ref": {"enum": payload["evidence_ids"]}, "assessment": text}
    end = ["done", "drop"] if payload["self"]["goal"] else []
    return {"anyOf": [
        _object({"verdict": {"enum": [verdict, *end]}, **common, **goal, "days": days}, **values, trait=trait)
        for verdict, goal in (("keep", {}), ("revise", aims))]}


def _action(view):
    learning = "effort" in view
    text = {"type": "string", "minLength": 1}
    number = {"type": "integer"}
    strings = {"type": "array", "items": text}
    data = {"type": "object", "additionalProperties": True}
    site = {"enum": view["sites"]}

    def action(kind, **fields):
        return _object({"type": {"const": kind}, **fields})

    food = {"item": {"const": "food"}, "qty": number}
    records = mind.evidence(view)
    source = {"source": {"enum": list(records)}} if view.get("inquiry") and records else {}
    parts = {"materials": data, "items": strings}
    aid = {"aid": text} if learning else {}
    operation = {"operation": text}
    act = {"anyOf": [
        action("wait"), _object({"type": {"const": "rest"}}, bed=text),
        action("take", container=text, **food), action("put", container=text, **food),
        action("give", to=text, **food),
        _object({"type": {"const": "use"}, **operation, "device": text}, args=data, **aid),
        _object({"type": {"const": "make"}, "name": text}, **parts, **aid),
        _object({"type": {"const": "handle"}, "item": text, **operation}, to=text, qty=number),
        _object({"type": {"const": "exchange"}, "operation": {"const": "offer"},
                 "to": text, "item": text, "qty": number, "until": number}, due=number),
        action("exchange", operation={"enum": ["cancel", "accept", "repay"]}, id=text),
        _object({"type": {"const": "record"}, "operation": {"const": "create"}, "name": text, "text": text}, **source),
        _object({"type": {"const": "record"}, "operation": {"const": "write"}, "id": text, "text": text}, **source),
        action("record", operation={"enum": ["grant", "revoke"]}, id=text, resident=text,
               right={"enum": ["write", "withdraw"]}),
        action("record", operation={"const": "transfer"}, id=text, resident=text),
        action("record", operation={"enum": ["deposit", "withdraw"]}, id=text, qty=number),
        _object({"type": {"const": "invoke"}, "name": text, **operation, "args": data},
                device=text, pack=number, food=number, proof=text, **parts),
    ]}
    core = {"site": site, "action": act}
    options = {"expect": text, "message": data, "receive_from": strings,
               "co_parent": {"type": ["string", "null"]}, "need": text}
    refs = list(records) + [n["id"] for n in view.get("journal", []) if n["id"] not in records]
    if refs:
        options["ref"] = {"enum": refs}
    if learning:
        act["anyOf"].extend([
            action("build", operation={"const": "start"}, name=text, materials=data),
            action("build", operation={"const": "add"}, id=text, item=text),
            _object({"type": {"const": "build"}, "operation": {"const": "work"}, "id": text},
                    tool=text, **aid),
            action("build", operation={"const": "dismantle"}, id=text),
        ])
    future = _object(core, intent=text, **options)
    if view.get("inquiry"):
        claims = [k for k, record in records.items() if mind.statement(record)]
        if claims:
            options["check"] = {"enum": claims}
    if learning:
        examples = [k for k, e in records.items() if mind.example_for(e, view["self"]["id"])]
        if examples:
            options["learn_from"] = {"enum": examples}
    return _object({"intent": text, **core}, **options,
                   plan={"type": "array", "items": future, "maxItems": 6},
                   after=number, watch=text, watch_board=text, repeat=number,
                   reflection=data, lookup=text, recall=text, rethink={"type": "boolean"})


def response_format(payload):
    schema = _action(payload) if "sites" in payload else _review(payload)
    return {"type": "json_schema", "json_schema": {"name": "decision", "schema": schema}}
