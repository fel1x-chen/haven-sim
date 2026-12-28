"""Constrain a local decoder to the wire format. Settlement stays in the engine."""

from . import beliefs, mind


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
    name = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9 _-]{0,47}$"}
    note = text | {"maxLength": 240}
    keyword = text | {"maxLength": 64}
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
        _object({"type": {"const": "make"}, "name": name}, **parts, **aid),
        _object({"type": {"const": "handle"}, "item": text, **operation}, to=text, qty=number),
        _object({"type": {"const": "exchange"}, "operation": {"const": "offer"},
                 "to": text, "item": text, "qty": number, "until": number}, due=number),
        action("exchange", operation={"enum": ["cancel", "accept", "repay"]}, id=text),
        _object({"type": {"const": "record"}, "operation": {"const": "create"}, "name": name, "text": note}, **source),
        _object({"type": {"const": "record"}, "operation": {"const": "write"}, "id": keyword, "text": note}, **source),
        action("record", operation={"enum": ["grant", "revoke"]}, id=text, resident=text,
               right={"enum": ["write", "withdraw"]}),
        action("record", operation={"const": "transfer"}, id=text, resident=text),
        action("record", operation={"enum": ["deposit", "withdraw"]}, id=text, qty=number),
        _object({"type": {"const": "invoke"}, "name": text, **operation, "args": data},
                device=text, pack=number, food=number, proof=text, **parts),
    ]}
    core = {"site": site, "action": act}
    evidence = {"source": text, "proof": text, "promise": data}
    speech = {"reply_to": text, "delegate": text, "suggested": {"type": "array", "items": data}, **evidence}
    message = {"anyOf": [
        _object({"type": {"const": "say"}, "channel": {"enum": ["board", "local"]}, "text": text}, **speech),
        _object({"type": {"const": "say"}, "channel": {"const": "direct"}, "to": text, "text": text}, **speech),
        _object({"type": {"const": "respond"}, "ref": text,
                 "stance": {"enum": ["support", "oppose", "withdraw"]}}, text=text, **evidence),
    ]}
    options = {"expect": note, "message": message, "receive_from": strings,
               "co_parent": {"type": ["string", "null"]}, "need": text}
    refs = list(records) + [n["id"] for n in view.get("journal", []) if n["id"] not in records]
    if refs:
        options["ref"] = {"enum": refs}
    if learning:
        act["anyOf"].extend([
            action("build", operation={"const": "start"}, name=name, materials=data),
            action("build", operation={"const": "add"}, id=text, item=text),
            _object({"type": {"const": "build"}, "operation": {"const": "work"}, "id": text},
                    tool=text, **aid),
            action("build", operation={"const": "dismantle"}, id=text),
        ])
    future = _object(core, intent=text, **options)
    private = {}
    if "beliefs" in view:
        if view["beliefs"]:
            review = _object({"id": {"enum": list(view["beliefs"])},
                              "verdict": {"enum": list(beliefs.VERDICTS)}, "why": note})
            private["reconsider"] = {"anyOf": [review, {"type": "null"}]}
        rule = _object(
            {"idea": note, "on": keyword, "predict": {"enum": list(beliefs.PREDICTIONS)}},
            site=site, hour={"type": "integer", "minimum": 0, "maximum": 23}, device=keyword, who=keyword)
        private["hypothesis"] = {"anyOf": [rule, {"type": "null"}]}
    if view.get("inquiry"):
        claims = [k for k, record in records.items() if mind.statement(record)]
        if claims:
            options["check"] = {"enum": claims}
    if learning:
        examples = [k for k, e in records.items() if mind.example_for(e, view["self"]["id"])]
        if examples:
            options["learn_from"] = {"enum": examples}
    reflection = _object({"note": note}, outlook=note, ref=text, about=text, revises=text,
                         trust={"enum": [-1, 0, 1]})
    return _object({**private, "intent": text, **core}, **options,
                   plan={"type": "array", "items": future, "maxItems": 6},
                   after=number | {"minimum": 1, "maximum": 168}, watch=text, watch_board=keyword,
                   repeat=number | {"minimum": 0, "maximum": 30},
                   reflection=reflection, lookup=keyword, recall=keyword, rethink={"type": "boolean"})


def response_format(payload):
    schema = _action(payload) if "sites" in payload else _review(payload)
    return {"type": "json_schema", "json_schema": {"name": "decision", "schema": schema}}
