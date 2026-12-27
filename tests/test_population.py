import json
import unittest
from random import Random

from haven.population import active_ids, end_day, new_world


def stock(world):
    return sum(world["stores"].values()) + sum(r["food"] for r in world["residents"].values())


class PopulationTests(unittest.TestCase):
    def test_seed_and_initial_resources(self):
        world = new_world()
        self.assertEqual(new_world(), json.loads(json.dumps(world)))
        self.assertEqual((len(active_ids(world)), stock(world), world["beds"]), (100, 3000, 80))
        self.assertEqual(len({r["name"] for r in world["residents"].values()}), 100)
        small = new_world(12)
        self.assertEqual((stock(small), small["beds"], small["capacity"]), (360, 8, 1))
        self.assertEqual(set(small["stores"]), {"north", "south", "A", "B"})

    def test_birth_and_death_leave_stock_and_headcount_intact(self):
        world = new_world(4, provisioned=False)
        world["demography"] = "fixed"
        world["births"].append({"day": 1, "parents": ["R004"], "name": "Ruby Reed"})
        world["deaths"]["R004"] = 1
        people = world["residents"]
        people["R004"]["site"] = "H02"
        events = end_day(world, Random(1))
        self.assertEqual([e["kind"] for e in events], ["birth", "death"])
        self.assertEqual(sum(p["alive"] for p in people.values()), 4)
        self.assertEqual(active_ids(world), ["R001", "R002", "R003"])
        self.assertEqual(world["stores"]["estate:R004"], 3)
        self.assertEqual(world["store_sites"]["estate:R004"], "H02")
        self.assertEqual(stock(world), 120)
        self.assertEqual(people["R005"]["parents"], ["R004"])
        self.assertEqual(people["R005"]["carers"], [])
        world["day"] = 2
        care, = end_day(world, Random(2))
        self.assertEqual((care["kind"], care["qty"]), ("care", 0))
        world["day"] = 3
        people["R005"]["carers"].append("R001")
        care, = end_day(world, Random(3))
        self.assertEqual((care["provider"], care["qty"]), ("R001", 1))
        self.assertEqual(stock(world), 119)
        self.assertEqual(people["R001"]["food"], 2)
        self.assertEqual(people["R005"]["days_hungry"], 0)

    def test_mutual_consent_delay_and_independence(self):
        world = new_world(2)
        rng = Random(4)
        world["population_rules"].update(birth_chance=1, birth_delay=1, death_chance=0)
        people = world["residents"]
        people["R001"]["co_parent"] = "R002"
        end_day(world, rng)
        self.assertFalse(world["births"])
        world["day"] = 2
        people["R002"]["co_parent"] = "R001"
        end_day(world, rng)
        self.assertEqual(world["births"], [{"day": 3, "parents": ["R001", "R002"]}])
        world["day"] = 3
        birth, = end_day(world, rng)
        self.assertEqual(birth["kind"], "birth")
        self.assertNotIn("R003", active_ids(world))
        world["day"] = 3 + 18 * 365 - 1
        end_day(world, rng)
        self.assertIn("R003", active_ids(world))
        self.assertFalse(people["R003"]["carers"])

    def test_only_natural_mode_applies_mortality_rules(self):
        world = new_world(2, provisioned=False)
        world["residents"]["R001"]["days_hungry"] = 7
        world["population_rules"].update(risk_age=18, death_chance=1)
        world["demography"] = "fixed"
        self.assertEqual(end_day(world, Random(1)), [])
        world["demography"] = "natural"
        world["day"] = 2
        events = end_day(world, Random(1))
        self.assertEqual([e["reason"] for e in events], ["hunger", "age"])
        self.assertFalse(active_ids(world))
