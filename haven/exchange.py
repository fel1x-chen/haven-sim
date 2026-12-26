"""Private standing offers and voluntary settlement of deferred food payments."""

from . import objects
from .rules import RuleError, _require, _text


def validate(action):
    op = action.get("operation")
    if op == "offer":
        fields = {"type", "operation", "to", "item", "qty", "until"}
        _require(fields <= action.keys() <= fields | {"due"}, "invalid_arguments")
        _require(_text(action["to"], 64) and _text(action["item"], 64), "invalid_offer")
        _require(type(action["qty"]) is int and 1 <= action["qty"] <= 12, "invalid_goods")
        _require(type(action["until"]) is int and action["until"] > 0, "invalid_offer")
        if "due" in action:
            _require(type(action["due"]) is int and action["due"] > action["until"], "invalid_offer")
    else:
        _require(op in ("accept", "cancel", "repay"), "unknown_operation")
        _require(action.keys() == {"type", "operation", "id"} and _text(action["id"], 64), "invalid_arguments")


def _active(world, deal):
    people = world["residents"]
    if not people[deal["seller"]]["alive"] or not people[deal["buyer"]]["alive"]:
        return False
    if deal["status"] == "owed":
        return True
    obj = world["objects"].get(deal["item"])
    return (world["day"] <= deal["until"] and obj is not None
            and obj["holder"] == deal["seller"] and obj["food"] == deal["food"])


def visible(world, actor):
    result = {}
    for key, deal in world.get("exchanges", {}).items():
        if actor in (deal["seller"], deal["buyer"]) and _active(world, deal):
            result[key] = deal.copy()
            if deal["status"] == "owed" and world["day"] > deal["due"]:
                result[key]["overdue"] = True
    return result


def _offer(world, actor, action, intents, locked):
    buyer, item = action["to"], action["item"]
    qty, until = action["qty"], action["until"]
    _require(buyer in intents and buyer != actor, "invalid_recipient")
    _require(until >= world["day"], "invalid_offer")
    obj = world["objects"].get(item)
    _require(obj and obj["holder"] == actor and item not in locked, "item_not_held")
    deal = {"seller": actor, "buyer": buyer, "item": item, "name": obj["name"],
            "food": obj["food"], "qty": qty, "until": until, "status": "open"}
    if "due" in action:
        deal["due"] = action["due"]
    serial = world.get("next_exchange", 1)
    world["next_exchange"] = serial + 1
    return f"X{serial}", deal


def _resolve(world, actor, action, carried, locked):
    key, op = action["id"], action["operation"]
    deal = world["exchanges"].get(key)
    _require(deal and _active(world, deal), "unavailable_exchange")
    seller, buyer = deal["seller"], deal["buyer"]
    if op == "cancel" and actor == seller and deal["status"] == "open":
        return key, deal | {"status": "cancelled"}
    expected = "accept" if deal["status"] == "open" else "repay"
    _require(actor == buyer and op == expected, "unavailable_exchange")
    people = world["residents"]
    _require(people[buyer]["site"] == people[seller]["site"], "recipient_absent")

    pay_now = op == "repay" or "due" not in deal
    qty = deal["qty"]
    if pay_now:
        _require(carried[buyer] >= qty, "insufficient_food")
        _require(people[seller]["food"] + qty <= 12, "bag_full")
    if op == "accept":
        # Acceptance authorizes just this handover, never a general receive_from.
        give = {"operation": "give", "item": deal["item"], "to": buyer}
        objects.handle(world, seller, give, {buyer: {"receive_from": [seller]}}, locked)
    if pay_now:
        people[buyer]["food"] -= qty
        people[seller]["food"] += qty
    return key, deal | {"status": "settled" if pay_now else "owed"}


def settle(world, intents, events, carried, locked):
    if not events and not world.get("exchanges"):
        return
    deals = world.setdefault("exchanges", {})

    def priority(event):
        op = intents[event["actor"]]["action"].get("operation")
        return 0 if op == "cancel" else 2 if op == "offer" else 1

    # Revocations take precedence. No one can accept a guessed ID from this round.
    for event in sorted(events, key=priority):
        actor = event["actor"]
        action = intents[actor]["action"]
        op = action.get("operation")
        event["details"] = {"operation": op}
        try:
            validate(action)
            if op == "offer":
                key, deal = _offer(world, actor, action, intents, locked)
            else:
                key, deal = _resolve(world, actor, action, carried, locked)
        except RuleError as exc:
            event["reason"] = str(exc)
            continue
        if deal["status"] in ("open", "owed"):
            deals[key] = deal
        else:
            del deals[key]
        event["details"].update(id=key, **deal)
    world["exchanges"] = {key: d for key, d in deals.items() if _active(world, d)}
