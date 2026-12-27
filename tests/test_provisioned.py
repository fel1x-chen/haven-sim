from unittest import TestCase

from haven.engine import observation, stock
from haven.population import new_world
from tests.test_settlement import act
from tests.test_society import step


class ProvisionedTests(TestCase):
    def test_empty_stores_do_not_interrupt_a_week_off(self):
        w = new_world(1)
        w["stores"] = dict.fromkeys(w["stores"], 0)
        person = w["residents"]["R001"]
        person.update(food=0, energy=0)
        step(w, R001={"after": 168})
        for _ in range(20):
            frame = step(w)
            self.assertEqual(frame["decisions"], 0)
        self.assertEqual(w["day"], 8)
        self.assertEqual(w["alarms"]["R001"]["reason"], "timer")
        self.assertTrue(person["alive"])
        self.assertEqual((stock(w), person["days_hungry"], person["energy"]), (0, 0, 100))
        self.assertNotIn("outcome", observation(w, "R001"))

    def test_child_meals_neither_spend_nor_create_property_even_without_a_carer(self):
        w = new_world(1)
        w["births"].append({"day": 1, "parents": ["R001"]})
        w["deaths"]["R001"] = 2
        before = stock(w)
        w["slot"] = "night"
        step(w)
        child = w["residents"]["R002"]
        for carers in (["R001"], []):
            self.assertEqual(child["carers"], carers)
            step(w)
            step(w)
            night = step(w)
            care, = [e for e in night["events"] if e["kind"] == "care"]
            self.assertEqual((care["provider"], care["meal"], care["qty"]), (None, "basic", 1))
            self.assertEqual((stock(w), child["food"], child["days_hungry"]), (before, 0, 0))

    def test_away_resident_keeps_home_until_moving_leaving_or_dying(self):
        w = new_world(3)
        people = w["residents"]
        step(w, R001=act("H01", "rest"), R002=act("H02", "rest"))
        self.assertNotIn("occupant", observation(w, "R003"))
        attempt = step(w, R002=act("H01", "rest"))
        self.assertEqual(next(e for e in attempt["events"] if e["actor"] == "R002")["reason"], "bed_taken")
        visitor = observation(w, "R002")
        self.assertEqual((visitor["occupant"], visitor["self"]["home"]), ("R001", "H02"))
        self.assertNotIn("R001", visitor["nearby"])
        step(w, R001=act("north"), R002=act("camp", "rest"))
        self.assertEqual(people["R001"]["site"], "H01")
        self.assertIsNone(people["R002"]["home"])
        step(w, R001=act("H02", "rest"), R003=act("H01"))
        self.assertEqual(people["R001"]["home"], "H02")
        self.assertIsNone(observation(w, "R003")["occupant"])
        w["deaths"]["R001"] = 2
        step(w)
        step(w)
        self.assertIsNone(people["R001"]["home"])
        step(w, R003=act("H02", "rest"))
        self.assertEqual(people["R003"]["home"], "H02")

    def test_harvest_gift_and_shelf_transfers_above_twelve(self):
        w = new_world(2)
        a, b = w["residents"].values()
        a["food"] = b["food"] = 12
        before = stock(w)
        step(w, R001=act("A", "use", device="A", operation="harvest"))
        self.assertEqual((a["food"], w["stores"]["A"]), (16, 0))
        gift = step(w, R001=act("square", "give", item="food", to="R002", qty=13),
                    R002={"receive_from": ["R001"]})
        self.assertEqual(next(e for e in gift["events"] if e["actor"] == "R001")["can_give"]["R002"], 16)
        self.assertEqual((a["food"], b["food"]), (3, 25))
        for op, expected in (("put", 19), ("take", 25)):
            step(w, R002=act("north", op, container="north", item="food", qty=6))
            self.assertEqual((b["food"], stock(w)), (expected, before + 4))
