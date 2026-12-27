"""Physical outcomes for a single simultaneous round on Haven Island."""

from collections import Counter

from . import assembly, commons, exchange, extensions, objects, skills
from .rules import RuleError


def farms(world: dict) -> list[str]:
    return [site for site in "ABCDE" if site in world["stores"]]


def sites(world: dict) -> set[str]:
    return {
        "square", "station", "north", "south", "camp", "hospital",
        "factory1", "factory2", "factory3", *farms(world),
        *(f"H{n:02}" for n in range(1, world["beds"] + 1)),
    }


def _transfer(world, intents, actor, action, stock, carried):
    people = world["residents"]
    person = people[actor]
    stores = world["stores"]
    kind, qty = action["type"], action.get("qty")
    if action.get("item") != "food" or type(qty) is not int or qty <= 0:
        return "invalid_goods"

    if kind == "give":
        target = action.get("to")
        if not isinstance(target, str) or target == actor or target not in intents:
            return "invalid_recipient"
        recipient = people[target]
        if not recipient["alive"] or recipient["site"] != person["site"]:
            return "recipient_absent"
        allowed = intents[target].get("receive_from")
        if not isinstance(allowed, list) or actor not in allowed:
            return "no_consent"
        if carried[actor] < qty:
            return "insufficient_food"
        if not world.get("provisioned") and recipient["food"] + qty > 12:
            return "bag_full"
        person["food"] -= qty
        recipient["food"] += qty
        return ""

    box = action.get("container")
    if not isinstance(box, str) or box not in stores:
        return "unknown_container"
    if world.get("store_sites", {}).get(box, box) != person["site"]:
        return "wrong_site"
    if qty > 6:
        return "carry_limit"
    if kind == "take":
        if stock[box] < qty:
            return "insufficient_stock"
        if not world.get("provisioned") and person["food"] + qty > 12:
            return "bag_full"
        stock[box] -= qty
        stores[box] -= qty
        person["food"] += qty
    else:
        if carried[actor] < qty:
            return "insufficient_food"
        stores[box] += qty
        person["food"] -= qty
    return ""


def settle(world: dict, intents: dict, order: list[str]) -> list[dict]:
    """Apply one round, resolving contention by the supplied order alone."""
    if len(order) != len(intents) or set(order) != intents.keys():
        raise ValueError("Order must contain each active resident exactly once")
    people = world["residents"]
    slot = world["slot"]
    if slot == "am":
        world["lines"] = []

    # New deposits, spilled harvests and incoming gifts cannot be spent this round.
    stock = world["stores"].copy()
    carried = {actor: people[actor]["food"] for actor in order}
    destinations = sites(world)
    fields = farms(world)
    events = []
    workers = Counter()
    provisioned = world.get("provisioned")
    beds = {p["home"] for p in people.values() if p.get("home")}
    staffed = False
    transfers = []
    exchanges = []
    harvests = []
    tools = extensions.live(world)
    touched = set()
    available = {site: parts.copy() for site, parts in world.get("materials", {}).items()}
    locked = set()
    changed_records = set()
    jobs = []
    learning = world.get("learning")
    # An installation can help throughout its last round, starting one round after completion.
    aids = {key: p for key, p in world.get("assemblies", {}).items() if p["complete"]}

    for actor in order:
        person = people[actor]
        intent = intents[actor]
        site, action = intent.get("site"), intent.get("action")
        kind = action.get("type") if isinstance(action, dict) else None
        event = {
            "kind": "action", "actor": actor, "site": person["site"],
            "action": kind if isinstance(kind, str) else "invalid",
            "reason": "", "details": {},
        }
        events.append(event)
        if not person["alive"]:
            event["reason"] = "inactive"
            continue
        if not isinstance(site, str) or site not in destinations:
            event["reason"] = "unknown_site"
            continue
        person["site"] = event["site"] = site
        if kind == "wait":
            continue
        aid = None
        if learning and isinstance(action, dict) and "aid" in action:
            if isinstance(action["aid"], str):
                aid = aids.get(action["aid"])
            if (not aid or aid["site"] != site
                    or not (kind in ("use", "make") or kind == "build" and action.get("operation") == "work")):
                event["reason"] = "unavailable_aid"
                continue
        if kind in ("invoke", "make", "handle", "record") or (kind == "build" and learning):
            jobs.append((event, aid))
        elif kind == "exchange":
            exchanges.append(event)
        elif kind in ("take", "put", "give"):
            transfers.append(event)
        elif kind == "rest":
            if provisioned:
                home = None if site == "camp" else site
                if (home and not home.startswith("H")) or action.get("bed", site) != site:
                    event["reason"] = "invalid_bed"
                elif home in beds and home != person["home"]:
                    event["reason"] = "bed_taken"
                else:
                    beds.discard(person["home"])
                    person["home"] = home
                    if home:
                        beds.add(home)
                    event["details"] = {"bed": home}
            elif slot != "night":
                event["reason"] = "wrong_slot"
            elif not site.startswith("H") or action.get("bed") != site:
                event["reason"] = "invalid_bed"
            elif site in beds:
                event["reason"] = "bed_taken"
            else:
                beds.add(site)
                event["details"] = {"bed": site}
        elif kind == "use":
            device, operation = action.get("device"), action.get("operation")
            if operation not in ("route", "harvest"):
                event["reason"] = "unknown_operation"
                event["details"] = {"device": device, "operation": operation}
                continue
            event["action"] = operation
            cost = skills.cost(world, actor, operation, 10, aid)
            if slot != "am":
                event["reason"] = "wrong_slot"
            elif person["energy"] < cost:
                event["reason"] = "exhausted"
            elif operation == "route":
                args = action.get("args")
                lines = args.get("lines") if isinstance(args, dict) else None
                if site != "station" or device != "switch":
                    event["reason"] = "wrong_device"
                elif (not isinstance(lines, list) or len(lines) > world["capacity"]
                      or not all(line in fields for line in lines) or len(set(lines)) != len(lines)):
                    event["reason"] = "invalid_lines"
                elif staffed:
                    event["reason"] = "switch_taken"
                else:
                    staffed = True
                    world["lines"] = lines.copy()
                    event["details"] = {"lines": lines.copy()}
            elif site not in fields or device != site:
                event["reason"] = "wrong_device"
            elif workers[site] >= 4:
                event["reason"] = "farm_full"
            else:
                workers[site] += 1
                harvests.append(event)
            if not event["reason"]:
                person["energy"] -= cost
                if learning:
                    event["details"].update(energy=cost, base_energy=10)
                    if "aid" in action:
                        event["details"]["aid"] = action["aid"]
        else:
            event["reason"] = "unknown_action"

    # Observer-only alternatives after arrival, before stock changes or competition.
    by_actor = {e["actor"]: e for e in events}
    for target in order:
        for giver in intents[target].get("receive_from", []):
            if giver in by_actor and giver != target and people[giver]["site"] == people[target]["site"]:
                qty = carried[giver] if provisioned else min(carried[giver], 12 - carried[target])
                if qty > 0:
                    by_actor[giver].setdefault("can_give", {})[target] = qty

    for event in harvests:
        site = event["site"]
        person = people[event["actor"]]
        qty = 6 if site in world["lines"] else 4
        overflow = 0 if provisioned else max(0, person["food"] + qty - 12)
        person["food"] += qty - overflow
        world["stores"][site] += overflow
        event["details"].update(qty=qty, overflow=overflow)

    for event, aid in jobs:
        actor = event["actor"]
        action = intents[actor]["action"]
        try:
            if event["action"] == "make":
                event["details"] = objects.make(world, actor, action, action.get("name"), available, locked, aid=aid)
            elif event["action"] == "build":
                event["details"] = assembly.apply(world, actor, action, locked, aid=aid)
            elif event["action"] == "handle":
                event["details"] = objects.handle(world, actor, action, intents, locked)
            elif event["action"] == "record":
                event["details"] = commons.apply(world, actor, action, changed_records, carried)
            else:
                event["reason"] = extensions.invoke(tools, action, event, intents.keys(), world["day"], touched,
                                                    world=world, available=available, locked=locked)
        except RuleError as exc:
            event["reason"] = str(exc)
            if event["action"] == "handle" and event["reason"] == "unknown_operation":
                event["details"] = {"item": action["item"], "operation": action["operation"]}

    for event in transfers:
        actor = event["actor"]
        action = intents[actor]["action"]
        event["reason"] = _transfer(world, intents, actor, action, stock, carried)
        keys = ("to", "qty") if action["type"] == "give" else ("container", "qty")
        event["details"] = {key: action.get(key) for key in keys}

    exchange.settle(world, intents, exchanges, carried, locked)

    nights = []
    for event in events:
        event["ok"] = not event["reason"]
        actor = event["actor"]
        person = people[actor]
        if learning and event["ok"]:
            skills.practice(person, event)
        if slot != "night" or not person["alive"]:
            continue
        if provisioned:
            home = person["home"]
            person["site"] = home or person["site"]
            person["energy"] = min(100, person["energy"] + (20 if home else 15))
            nights.append({"kind": "night", "actor": actor, "site": person["site"],
                           "ate": True, "meal": "basic", "bed": bool(home)})
            continue
        bed = event["action"] == "rest" and event["ok"]
        if not bed:
            person["site"] = "camp"
        ate = person["food"] > 0
        if ate:
            person["food"] -= 1
        person["days_hungry"] = 0 if ate else person.get("days_hungry", 0) + 1
        energy = person["energy"] + (15 if bed else 5) - (0 if ate else 15)
        person["energy"] = min(100, max(0, energy))
        nights.append({"kind": "night", "actor": actor, "site": person["site"],
                       "ate": ate, "bed": bed})
    return events + nights
