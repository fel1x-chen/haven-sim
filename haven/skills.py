"""Practice changes the cost of a choice, never which choice is made."""

from math import isqrt


def cost(world, actor, skill, base, aid=None):
    if not world.get("learning"):
        return base
    count = world["residents"][actor].get("skills", {}).get(skill, 0)
    saving = min(isqrt(count), base // 2)
    if aid:
        saving += isqrt(aid["work"])
    return max(1, base - saving)


def practice(person, event):
    action = event["action"]
    details = event["details"]
    if action == "invoke" and "product" in details:
        action = "make"
    if action in ("make", "harvest", "route") or (action == "build" and details["operation"] == "work"):
        counts = person.setdefault("skills", {})
        counts[action] = counts.get(action, 0) + 1
