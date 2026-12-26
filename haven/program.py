"""Bridge a resident's explicit consent and public extension state to the sandbox."""

from copy import deepcopy

from . import mind, objects, rules, sandbox, timing
from .rules import RuleError, _identifier, _require, _text


def validate(spec):
    _require(isinstance(spec, dict) and spec.keys() == {"name", "description", "operations", "source"},
             "spec needs exactly name, description, operations, source")
    _require(_identifier(spec["name"]) and _text(spec["description"], 240), "invalid spec name or description")
    ops = spec["operations"]
    _require(isinstance(ops, dict) and 1 <= len(ops) <= 12, "expected 1..12 operations")
    for name, op in ops.items():
        _require(_identifier(name) and isinstance(op, dict) and op.keys() == {"description", "inputs"}
                 and _text(op["description"], 240), "each operation needs description, inputs")
        inputs = op["inputs"]
        _require(isinstance(inputs, dict) and len(inputs) <= 12 and "id" not in inputs
                 and all(_identifier(k) and v in ("text", "int", "resident") for k, v in inputs.items()),
                 "inputs: text/int/resident only, id is implicit")
    sandbox.check_source(spec["source"])


def _value(value, depth=0):
    if depth > 8:
        return False
    if isinstance(value, dict):
        return all(0 < len(key) <= 100 and _value(v, depth + 1) for key, v in value.items())
    if isinstance(value, list):
        return all(_value(v, depth + 1) for v in value)
    if type(value) is int:
        return abs(value) <= 1_000_000_000
    return value is None or type(value) in (bool, str)


def apply(world, project, actor, action, active, available, locked):
    spec, records = project["spec"], project["records"]
    op, args = action.get("operation"), action.get("args")
    rules.arguments(spec, op, args, actor, active)
    rid = args["id"]
    person = world["residents"][actor]
    old = records.get(rid, {"owner": actor, "reserve": 0, "data": {}})
    proof = None
    if "proof" in action:
        proof = mind.receipt(world, actor, action["proof"])
        _require(proof is not None, "unavailable_proof")
    supplied = objects.components(world, actor, action, locked)
    parts = action.get("materials", {})
    _require(isinstance(parts, dict) and all(k in ("wood", "metal", "fiber") and type(v) is int
             and 0 < v <= 8 for k, v in parts.items()), "invalid_materials")
    food = action.get("food", 0)
    _require(type(food) is int and -12 <= food <= 12, "invalid_goods")
    pack = action.get("pack", 0)
    _require(type(pack) is int and -12 <= pack <= 12, "invalid_goods")
    _require("pack" not in action or "device" in action, "wrong_device")
    device = None
    if "device" in action:
        device = objects.device(world, actor, action["device"], spec["name"], supplied, locked)
    ctx = {"actor": actor, "day": world["day"], "slot": world["slot"], "site": person["site"],
           "hour": timing.hour(world), "farms": [k for k in "ABCDE" if k in world["stores"]],
           "lines": world["lines"], "owner": old["owner"], "exists": rid in records,
           "reserve": old["reserve"], "food": food, "proof": proof, "items": supplied,
           "materials": parts, "device": device | {"id": action["device"]} if device else None, "pack": pack}
    result = sandbox.run(spec["source"], ctx, old["data"], op, args)
    if result.keys() == {"error"} and _text(result["error"], 160):
        raise Refusal(result["error"])
    _require({"state", "text"} <= result.keys() <= {"state", "text", "product", "food", "pack"}
             and isinstance(result["state"], dict) and _value(result["state"])
             and _text(result["text"], 240), "return state (object), text (1..240), optional food, product, pack")
    _require(type(result.get("food", 0)) is int and result.get("food", 0) == food, "no_consent")
    _require(type(result.get("pack", 0)) is int and result.get("pack", 0) == pack, "no_consent")
    _require(old["reserve"] + food >= 0, "empty_reserve")
    if device:
        _require(0 <= device["food"] + pack <= device["capacity"], "item_capacity")
    _require(0 <= person["food"] - food - pack <= 12, "insufficient_food" if food + pack > 0 else "bag_full")

    # No mutation until all output and account checks have passed. make validates before committing.
    details = {"result": result["text"]}
    if proof:
        details["proof"] = proof["id"]
    if "product" in result:
        details["product"] = objects.make(world, actor, action, result["product"], available, locked,
                                           tool=spec["name"])
    if food:
        details["food"] = food
    if device:
        device["food"] += pack
        locked.add(action["device"])
        details.update(device=action["device"], pack=pack, device_food=device["food"])
    person["food"] -= food + pack
    record = {"owner": old["owner"], "reserve": old["reserve"] + food, "data": result["state"]}
    records.pop(rid, None)
    records[rid] = record
    details["changes"] = {rid: deepcopy(record)}
    return details


class Refusal(RuleError):
    """A deliberate rejection by an extension, distinct from a technical fault."""
