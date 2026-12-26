from unittest import TestCase

from haven import brains, engine, local, skills
from haven.population import new_world
from haven.settlement import settle


HARVEST = {"site": "A", "action": {"type": "use", "device": "A", "operation": "harvest"}}
MAKE = {"site": "factory1", "action": {"type": "make", "name": "Pin", "materials": {"wood": 1}}}


class SkillTests(TestCase):
    def test_practice_changes_feasibility_without_changing_the_yield_or_other_skills(self):
        w = new_world(2)
        first = engine.resolve(w, {"R001": HARVEST, "R002": MAKE}, 17)
        view = engine.observation(w, "R001")
        self.assertEqual(view["self"]["skills"], {"harvest": 1})
        self.assertEqual(view["effort"]["harvest"], 9)
        self.assertEqual(view["effort"]["route"], 10)
        self.assertEqual(engine.observation(w, "R002")["effort"]["make"][0], 1)
        for p in w["residents"].values():
            p["energy"] = 9
        w["slot"] = "am"
        success, failure = settle(w, {"R001": HARVEST, "R002": HARVEST}, ["R001", "R002"])
        self.assertEqual(success["details"], {"energy": 9, "base_energy": 10, "qty": 4, "overflow": 0})
        self.assertEqual(failure["reason"], "exhausted")
        self.assertEqual(w["residents"]["R002"]["skills"], {"make": 1})
        self.assertEqual(w["residents"]["R002"]["energy"], 9)
        self.assertEqual(w["residents"]["R001"]["skills"], {"harvest": 2})
        self.assertEqual(first["residents"]["R001"]["skills"], {"harvest": 1})

    def test_diminishing_returns_and_positive_cost(self):
        w = new_world(1)
        def effort(n):
            w["residents"]["R001"]["skills"] = {"harvest": n}
            return skills.cost(w, "R001", "harvest", 10)
        self.assertEqual([effort(n) for n in (0, 1, 3, 4, 25, 100)], [10, 9, 9, 8, 5, 5])
        self.assertEqual(skills.cost(w, "R001", "make", 2, {"work": 24}), 1)

    def test_new_actions_and_legacy_world_use_their_own_rules(self):
        plan = {"type": "build", "operation": "start", "name": "Frame", "materials": {"wood": 2}}
        decision = {"site": "A", "action": plan, "learn_from": "E1"}
        brains._validate(decision)
        for enabled in (True, False):
            w = new_world(1, learning=enabled)
            view = engine.observation(w, "R001")
            schema = local.response_format(view)["json_schema"]["schema"]["properties"]
            self.assertNotIn("learn_from", schema)
            self.assertNotIn("ref", schema)
            actions = schema["action"]["anyOf"]
            self.assertEqual(any(a["properties"]["type"]["const"] == "build" for a in actions), enabled)
            first = settle(w, {"R001": decision}, ["R001"])[0]
            self.assertEqual(first["ok"], enabled)
            for _ in range(2):
                settle(w, {"R001": HARVEST}, ["R001"])
            self.assertEqual(w["residents"]["R001"]["energy"], 51 if enabled else 50)
