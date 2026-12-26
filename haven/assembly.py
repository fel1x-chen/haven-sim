"""Fixed installations assembled from voluntarily contributed objects and labor."""

from collections import Counter
from copy import deepcopy
import re

from . import skills
from .rules import _require, _text


def validate(action):
    op = action.get("operation")
    fields = action.keys() - {"type", "operation"}
    if op == "start":
        _require(fields == {"name", "materials"}, "invalid_arguments")
        _require(_text(action["name"], 48) and re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]*", action["name"]),
                 "invalid_item_name")
        bill = action["materials"]
        _require(isinstance(bill, dict) and bill.keys() <= {"wood", "metal", "fiber"}
                 and all(type(n) is int and n > 0 for n in bill.values()) and 2 <= sum(bill.values()) <= 24,
                 "invalid_materials")
        return
    _require(op in ("add", "work", "dismantle"), "unknown_operation")
    _require(_text(action.get("id"), 64), "invalid_assembly")
    if op == "work":
        _require(fields <= {"id", "tool", "aid"}, "invalid_arguments")
    else:
        _require(fields == ({"id", "item"} if op == "add" else {"id"}), "invalid_arguments")
    _require(all(_text(action[k], 64) for k in fields - {"id"}), "invalid_arguments")


def matter(world):
    total = Counter()
    for project in world.get("assemblies", {}).values():
        total.update(project["parts"])
    return total


def visible(world, actor):
    projects = world.get("assemblies", {})
    site = world["residents"][actor]["site"]
    recent = list(projects)[-3:]
    return {key: deepcopy(p) for key, p in projects.items()
            if p["site"] == site or p["owner"] == actor or key in recent}


def _contribute(world, actor, action, project, locked, aid):
    _require(not project["complete"], "assembly_complete")
    key = action.get("item") or action.get("tool")
    if key:
        item = world["objects"].get(key)
        _require(item and item["holder"] == actor and key not in locked, "item_not_held")
    parts = project["parts"]
    if action["operation"] == "add":
        _require(not item["food"], "empty_item_first")
        merged = Counter(parts) + Counter(item["parts"])
        _require(merged <= Counter(project["materials"]), "parts_mismatch")
        project["parts"] = dict(merged)
        del world["objects"][key]
        return {"item": key}

    pending = sum(parts.values()) - project["work"]
    _require(pending > 0, "missing_parts")
    energy = skills.cost(world, actor, "build", 6, aid)
    person = world["residents"][actor]
    _require(person["energy"] >= energy, "exhausted")
    person["energy"] -= energy
    project["work"] += min(pending, 2 if key else 1)
    if key:
        locked.add(key)
    return {"base_energy": 6, "energy": energy, **{k: action[k] for k in ("tool", "aid") if k in action}}


def apply(world, actor, action, locked, *, aid=None):
    validate(action)
    person = world["residents"][actor]
    site, op = person["site"], action["operation"]
    receipt = {}
    if op == "start":
        serial = world.get("next_assembly", 1)
        key = f"B{serial}"
        world["next_assembly"] = serial + 1
        bill = action["materials"].copy()
        project = {"site": site, "owner": actor, "name": action["name"], "materials": bill,
                   "parts": {}, "work": 0, "required": sum(bill.values()), "complete": False}
        world.setdefault("assemblies", {})[key] = project
        locked.add(key)
    else:
        key = action["id"]
        project = world.get("assemblies", {}).get(key)
        _require(project and key not in locked, "unavailable_assembly")
        _require(project["site"] == site, "wrong_site")
        if op == "dismantle":
            owner = project["owner"]
            _require(owner == actor or not world["residents"][owner]["alive"], "not_authorized")
            if project["parts"]:
                store = world["materials"].setdefault(site, {})
                for part, qty in project["parts"].items():
                    store[part] = store.get(part, 0) + qty
            del world["assemblies"][key]
        else:
            receipt = _contribute(world, actor, action, project, locked, aid)
            if project["work"] == project["required"]:
                project["complete"] = True
                locked.add(key)
    return {"id": key, "operation": op, **deepcopy(project), **receipt}
