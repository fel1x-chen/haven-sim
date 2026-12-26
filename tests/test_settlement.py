from copy import deepcopy
import unittest

from haven.settlement import settle


def world(n=3, slot="am"):
    return {
        "slot": slot, "beds": 2, "capacity": 4, "lines": [],
        "stores": {"north": 6, "south": 0, **dict.fromkeys("ABCDE", 0)},
        "residents": {
            f"R{i}": {"site": "square", "food": 3, "energy": 70, "alive": True}
            for i in range(n)
        },
    }


def act(site, kind="wait", **args):
    return {"site": site, "action": {"type": kind, **args}}


def route(*lines):
    return act("station", "use", device="switch", operation="route", args={"lines": list(lines)})


def food(w):
    return sum(w["stores"].values()) + sum(p["food"] for p in w["residents"].values())


class SettlementTests(unittest.TestCase):
    def test_full_farms_use_this_mornings_switch_even_when_operator_goes_last(self):
        for lines, expected in [(None, 80), ("AB", 96), ("ABCD", 112)]:
            with self.subTest(lines=lines):
                w = world(22)
                w["lines"] = ["E"]
                w["residents"]["R0"]["food"] = 12
                before = food(w)
                actions = {f"R{i}": act(farm, "use", operation="harvest", device=farm)
                           for i, farm in enumerate("AAAABBBBCCCCDDDDEEEEA")}
                if lines:
                    actions["R21"] = route(*lines)
                events = settle(w, actions, list(actions))
                self.assertEqual(food(w) - before, expected)
                self.assertEqual(w["stores"]["A"], 6 if lines else 4)
                self.assertEqual(w["lines"], list(lines or ""))
                self.assertEqual(events[20]["reason"], "farm_full")
                self.assertEqual(w["residents"]["R20"]["energy"], 70)

    def test_invalid_shift_cannot_block_switch_and_empty_route_counts(self):
        w = world(4)
        w["residents"]["R0"]["energy"] = 9
        actions = {"R0": route("A"), "R1": route("A", "A"), "R2": route(), "R3": route("B")}
        events = settle(w, actions, list(actions))
        self.assertEqual([e["reason"] for e in events],
                         ["exhausted", "invalid_lines", "", "switch_taken"])
        self.assertEqual(w["lines"], [])

    def test_beds_follow_draw_order_not_submission_order(self):
        w = world(slot="night")
        w["residents"]["R0"]["food"] = 0
        copy = deepcopy(w)
        actions = {"R0": act("H01", "rest", bed="H01"), "R1": act("H01", "rest", bed="H01"),
                   "R2": act("H02", "rest", bed="H02")}
        order = ["R1", "R0", "R2"]
        events = settle(w, actions, order)
        self.assertEqual(events, settle(copy, dict(reversed(actions.items())), order))
        self.assertEqual(w, copy)
        self.assertEqual(events[1]["reason"], "bed_taken")
        self.assertEqual([e["bed"] for e in events[3:]], [True, False, True])
        self.assertEqual(w["residents"]["R0"]["site"], "camp")
        self.assertEqual(w["residents"]["R0"]["energy"], 60)
        self.assertEqual(w["residents"]["R0"]["days_hungry"], 1)
        self.assertEqual(w["residents"]["R1"]["food"], 2)
        self.assertEqual(w["residents"]["R1"]["energy"], 85)

    def test_only_opening_stock_available_to_competing_collectors(self):
        w = world()
        actions = {f"R{i}": act("north", kind, item="food", container="north", qty=qty)
                   for i, (kind, qty) in enumerate([("put", 3), ("take", 5), ("take", 2)])}
        events = settle(w, actions, list(actions))
        self.assertEqual([e["ok"] for e in events], [True, True, False])
        self.assertEqual(w["stores"]["north"], 4)
        self.assertEqual(food(w), 15)

    def test_gifts_require_consent_and_cannot_be_forwarded_immediately(self):
        w = world()
        actions = {
            "R0": act("A", "give", to="R1", item="food", qty=2),
            "R1": {**act("A", "give", to="R2", item="food", qty=4), "receive_from": ["R0"]},
            "R2": {**act("A"), "receive_from": ["R1"]},
        }
        events = settle(w, actions, list(actions))
        self.assertEqual(events[1]["reason"], "insufficient_food")
        self.assertEqual([p["food"] for p in w["residents"].values()], [1, 5, 3])
        actions["R1"] = act("A")
        self.assertEqual(settle(w, actions, list(actions))[0]["reason"], "no_consent")
        self.assertEqual(food(w), 15)

    def test_estate_is_only_accessible_at_its_actual_location(self):
        w = world()
        w["stores"]["estate:R4"] = 5
        w["store_sites"] = {"estate:R4": "H02"}
        actions = {f"R{i}": act(site, "take", container="estate:R4", item="food", qty=3)
                   for i, site in enumerate(["H01", "H02"])}
        events = settle(w, actions, list(actions))
        self.assertEqual([e["ok"] for e in events], [False, True])
        self.assertEqual(w["stores"]["estate:R4"], 2)

    def test_invalid_or_oversized_transfer_does_not_change_inventory(self):
        w = world()
        w["residents"]["R0"]["food"] = 11
        for qty in (True, 0, -2, 1.5, 7, 2):
            with self.subTest(qty=qty):
                intent = act("north", "take", container="north", item="food", qty=qty)
                event, = settle(w, {"R0": intent}, ["R0"])
                self.assertFalse(event["ok"])
                self.assertEqual(w["residents"]["R0"]["food"], 11)
                self.assertEqual(w["stores"]["north"], 6)
