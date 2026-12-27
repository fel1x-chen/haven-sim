"""Movable, reusable matter. Names carry no physical privileges."""

from collections import Counter
import re

from . import assembly, skills
from .rules import RuleError


def workshops(population):
    n = max(8, population * 2)
    return {"factory1": {"metal": n, "wood": n},
            "factory2": {"wood": n, "fiber": n},
            "factory3": {"fiber": n, "metal": n}}


def matter(world):
    total = assembly.matter(world)
    for quantity in world.get("materials", {}).values():
        total.update(quantity)
    for obj in world.get("objects", {}).values():
        total.update(obj["parts"])
    return +total


def visible(world, actor):
    site = world["residents"][actor]["site"]
    view = {
        "workshops": list(world["materials"]),
        "materials_here": world["materials"].get(site, {}),
        **({} if world.get("provisioned") else {"carried_weight": _load(world, actor)}),
        "objects": {key: item for key, item in world["objects"].items()
                    if item["holder"] == actor or item["site"] == site},
    }
    if projects := assembly.visible(world, actor):
        view["assemblies"] = projects
    return view


def _require(condition, code):
    if not condition:
        raise RuleError(code)


def check_food(world, balance):
    _require(balance >= 0, "insufficient_food")
    _require(world.get("provisioned") or balance <= 12, "bag_full")


def _load(world, actor):
    return sum(sum(item["parts"].values()) for item in world["objects"].values()
               if item["holder"] == actor)


def components(world, actor, action, locked):
    ids = action.get("items", [])
    _require(isinstance(ids, list) and all(isinstance(i, str) for i in ids)
             and len(ids) == len(set(ids)), "invalid_components")
    selected = {}
    for key in ids:
        obj = world.get("objects", {}).get(key)
        _require(obj and obj["holder"] == actor and key not in locked, "item_not_held")
        selected[key] = obj
    return selected


def device(world, actor, key, tool, supplied, locked):
    obj = world["objects"].get(key) if isinstance(key, str) else None
    _require(obj and obj["holder"] == actor and key not in locked, "item_not_held")
    _require(obj.get("tool") == tool, "wrong_device")
    _require(key not in supplied, "invalid_components")
    return obj


def make(world, actor, action, name, available, locked, tool=None, *, aid=None):
    _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,47}", name),
             "invalid_item_name")
    person = world["residents"][actor]
    site = person["site"]
    parts = action.get("materials", {})
    _require(isinstance(parts, dict) and all(type(n) is int and n > 0 for n in parts.values()),
             "invalid_materials")
    inputs = components(world, actor, action, locked)
    _require(not any(o["food"] for o in inputs.values()), "empty_item_first")
    _require(all(available.get(site, {}).get(k, 0) >= n for k, n in parts.items()),
             "missing_materials")
    recipe = Counter(parts)
    for obj in inputs.values():
        recipe.update(obj["parts"])
    _require(recipe, "missing_materials")
    if world.get("provisioned"):
        _require(recipe.total() <= 8, "item_too_large")
    else:
        _require(_load(world, actor) + sum(parts.values()) <= 8, "load_limit")
    base = 2 * recipe.total()
    cost = skills.cost(world, actor, "make", base, aid)
    _require(person["energy"] >= cost, "exhausted")

    for k, n in parts.items():
        available[site][k] -= n
        world["materials"][site][k] -= n
    for key in inputs:
        del world["objects"][key]
    person["energy"] -= cost
    key = f"O{world['next_object']}"
    world["next_object"] += 1
    item = {"name": name, "maker": actor, "parts": dict(recipe), "holder": actor,
            "site": None, "food": 0, "capacity": 2 * recipe.total()}
    if tool:
        item["tool"] = tool
    world["objects"][key] = item
    locked.add(key)
    details = {"item": key, "name": name, "parts": dict(recipe), "used": list(inputs), "energy": cost}
    if world.get("learning"):
        details["base_energy"] = base
        if "aid" in action:
            details["aid"] = action["aid"]
    return details


def handle(world, actor, action, intents, locked):
    key, op = action.get("item"), action.get("operation")
    obj = world.get("objects", {}).get(key) if isinstance(key, str) else None
    _require(obj and key not in locked, "unavailable_item")
    person = world["residents"][actor]
    site = person["site"]
    mass = sum(obj["parts"].values())
    details = {"item": key, "name": obj["name"], "operation": op}
    if op == "take":
        _require(obj["site"] == site, "unavailable_item")
        _require(world.get("provisioned") or _load(world, actor) + mass <= 8, "load_limit")
        obj.update(holder=actor, site=None)
    else:
        _require(obj["holder"] == actor, "item_not_held")
        if op == "drop":
            obj.update(holder=None, site=site)
        elif op == "give":
            target = action.get("to")
            _require(isinstance(target, str) and target in intents and target != actor, "invalid_recipient")
            _require(world["residents"][target]["site"] == site, "recipient_absent")
            _require(actor in intents[target].get("receive_from", []), "no_consent")
            _require(world.get("provisioned") or _load(world, target) + mass <= 8, "load_limit")
            obj["holder"] = target
            details.update(to=target, food=obj["food"])
        elif op == "dismantle":
            _require(not obj["food"], "empty_item_first")
            store = world["materials"].setdefault(site, {})
            for k, n in obj["parts"].items():
                store[k] = store.get(k, 0) + n
            details["parts"] = obj["parts"]
            del world["objects"][key]
        elif op in ("pack", "unpack"):
            n = action.get("qty")
            _require(type(n) is int and n > 0, "invalid_goods")
            change = n if op == "pack" else -n
            _require(0 <= obj["food"] + change <= obj["capacity"], "item_capacity")
            check_food(world, person["food"] - change)
            person["food"] -= change
            obj["food"] += change
            details["qty"] = n
        else:
            raise RuleError("unknown_operation")
    locked.add(key)
    return details


def release(world, actor, site):
    for obj in world.get("objects", {}).values():
        if obj["holder"] == actor:
            obj.update(holder=None, site=site)
