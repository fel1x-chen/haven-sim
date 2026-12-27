"""Initial residents and end-of-day demographic accounting for Haven."""

from random import Random

from . import objects


_FOUNDERS = (
    "Grace Miller", "Ethan Brooks", "Noah Cole", "Ava Reed", "Ben Carter", "Chloe Lewis",
)
_FIRST = "Oliver Emily Hazel Leo Ian Joel Mia Sam James Lily Theo Cara Anna Finn Isla Ruby".split()
_LAST = "Hayes Mason Price Bell Shaw West Woods Green Lane Moore Carter Stone Ford".split()
_TRAITS = ("冒险意愿", "耐心", "新鲜感需求", "社交需求", "自主需求",
           "竞争心", "同理心", "求知欲", "得失敏感度", "信任倾向")


def _resident(name, born_day, day, rng):
    # Preserve the former eight-way draw in the demographic stream, then sample traits independently.
    traits = Random(f"{name}:{born_day}:{rng.randrange(8)}")
    return {
        "name": name, "born_day": born_day, "age": (day - born_day) // 365,
        "alive": True, "site": "square", "food": 0, "energy": 70, "days_hungry": 0,
        "goal": "", "outlook": "", "parents": [], "carers": [], "co_parent": None,
        "temperament": {k: traits.randint(1, 10) for k in _TRAITS},
    }


def new_world(population: int = 100, seed: int = 42, *, learning=True, inquiry=True, provisioned=True) -> dict:
    if not 1 <= population <= 100:
        raise ValueError("Initial population must be between 1 and 100.")
    rng = Random(seed)
    names = [f"{first} {last}" for first in _FIRST for last in _LAST]
    rng.shuffle(names)
    residents = {}
    for index, name in enumerate((*_FOUNDERS, *names)[:population], start=1):
        resident = _resident(name, 1 - rng.randrange(18 * 365, 71 * 365), 1, rng)
        resident["food"] = 3
        if provisioned:
            resident["home"] = None
        residents[f"R{index:03d}"] = resident

    reserve = population * 27
    fields, beds, capacity = ("AB", 8, 1) if population == 12 else ("ABCDE", max(1, 4 * population // 5), 4)
    return {
        "day": 1, "slot": "am", "residents": residents, "learning": learning, "inquiry": inquiry,
        "provisioned": provisioned,
        "stores": {"north": reserve // 2, "south": reserve - reserve // 2, **dict.fromkeys(fields, 0)},
        "store_sites": {}, "beds": beds, "lines": [], "capacity": capacity,
        "demography": "natural", "births": [], "deaths": {},
        "materials": objects.workshops(population), "objects": {}, "next_object": 1,
        # Scenario assumptions, not estimates of real demographic rates.
        "population_rules": {
            "adult_age": 18, "birth_chance": 0.01, "birth_delay": 270,
            "risk_age": 65, "death_chance": 1 / 7300, "hunger_limit": 7,
        },
    }


def active_ids(world: dict) -> list[str]:
    age = world["population_rules"]["adult_age"]
    return [rid for rid, r in world["residents"].items() if r["alive"] and r["age"] >= age]


def _care(rid, child, people, provisioned):
    carers = [cid for cid in child["carers"] if people[cid]["alive"]]
    if provisioned:
        if carers:
            child["site"] = people[carers[0]]["site"]
        return {"kind": "care", "actor": rid, "site": child["site"], "provider": None,
                "qty": 1, "meal": "basic", "text": f"{child['name']} 获得基础餐。"}
    provider = next((cid for cid in carers if people[cid]["food"] > 0), None)
    if provider:
        adult = people[provider]
        adult["food"] -= 1
        adult["energy"] = max(0, adult["energy"] - 5)
        child["site"] = adult["site"]
        child["days_hungry"] = 0
        text = f"{adult['name']} 为 {child['name']} 提供了 1 份粮食。"
    else:
        child["days_hungry"] += 1
        reason = "照护人没有余粮" if carers else "暂无照护人"
        text = f"{child['name']} 未获得口粮，{reason}。"
    return {"kind": "care", "actor": rid, "site": child["site"], "provider": provider,
            "qty": int(provider is not None), "text": text}


def _plan_births(world, rng, adults):
    people, rules = world["residents"], world["population_rules"]
    pending = {rid for birth in world["births"] for rid in birth["parents"]}
    for rid in sorted(adults):
        other = people[rid]["co_parent"]
        if other not in adults or rid >= other or people[other]["co_parent"] != rid:
            continue
        if rid in pending or other in pending:
            continue
        if rng.random() < rules["birth_chance"]:
            world["births"].append({
                "day": world["day"] + rules["birth_delay"], "parents": [rid, other],
            })
            people[rid]["co_parent"] = people[other]["co_parent"] = None


def end_day(world: dict, rng: Random) -> list[dict]:
    """After adult meals, settle care, births and deaths. The caller advances the clock."""
    people, rules, day = world["residents"], world["population_rules"], world["day"]
    alive = [rid for rid, r in people.items() if r["alive"]]
    adults = set(active_ids(world))
    natural = world["demography"] == "natural"
    provisioned = world.get("provisioned")
    events = [_care(rid, people[rid], people, provisioned) for rid in alive if rid not in adults]
    if natural:
        _plan_births(world, rng, adults)

    for birth in world["births"]:
        if birth["day"] != day:
            continue
        parents = birth["parents"]
        name = birth.get("name") or f"{rng.choice(_FIRST)} {people[parents[0]]['name'].split()[-1]}"
        child = _resident(name, day, day, rng)
        if provisioned:
            child["home"] = None
        child["parents"] = parents
        child["carers"] = [cid for cid in birth.get("carers", parents) if cid in adults]
        child["site"] = people[child["carers"][0]]["site"] if child["carers"] else "hospital"
        rid = f"R{len(people) + 1:03d}"
        people[rid] = child
        events.append({"kind": "birth", "actor": rid, "site": child["site"],
                       "parents": parents, "text": f"{name} 出生。"})
    world["births"] = [b for b in world["births"] if b["day"] > day]

    for rid in alive:
        r = people[rid]
        if world["deaths"].get(rid) == day:
            del world["deaths"][rid]
            reason = "scheduled"
        elif natural and not provisioned and r["days_hungry"] >= rules["hunger_limit"]:
            reason = "hunger"
        elif natural and r["age"] >= rules["risk_age"] and rng.random() < rules["death_chance"]:
            reason = "age"
        else:
            r["age"] = (day + 1 - r["born_day"]) // 365
            if r["age"] >= rules["adult_age"]:
                r["carers"] = []
            continue

        estate = "estate:" + rid
        world["stores"][estate] = r["food"]
        world["store_sites"][estate] = r["site"]
        objects.release(world, rid, r["site"])
        r.update(alive=False, died_day=day, food=0, carers=[], co_parent=None)
        if provisioned:
            r["home"] = None
        for other in people.values():
            if rid in other["carers"]:
                other["carers"].remove(rid)
            if other["co_parent"] == rid:
                other["co_parent"] = None
        events.append({"kind": "death", "actor": rid, "site": r["site"], "reason": reason,
                       "text": f"{r['name']} 去世，留下 {world['stores'][estate]} 份粮食。"})
    return events
