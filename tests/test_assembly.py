from copy import deepcopy
from unittest import TestCase

from haven import assembly, daily, engine, objects
from haven.population import new_world
from haven.rules import RuleError
from haven.settlement import settle
from tests.test_engine import waiting


def build(op, **fields):
    if op != "start":
        fields.setdefault("id", "B1")
    return {"type": "build", "operation": op, **fields}


START = build("start", name="Field Frame", materials={"wood": 2, "fiber": 1})


class AssemblyTests(TestCase):
    def setUp(self):
        self.w = new_world(3)
        self.matter = objects.matter(self.w)
        actions = waiting(self.w)
        for rid, site, parts in (("R001", "factory1", {"metal": 1}),
                                 ("R002", "factory1", {"wood": 2}),
                                 ("R003", "factory3", {"fiber": 1})):
            actions[rid] = {"site": site, "action": {"type": "make", "name": "Piece", "materials": parts}}
        settle(self.w, actions, list(actions))
        for person in self.w["residents"].values():
            person["site"] = "A"
        self.initial_locks = set()
        self.start = assembly.apply(self.w, "R001", START, self.initial_locks)

    def test_contributions_use_real_parts_and_shared_labor(self):
        actions = waiting(self.w, "A")
        actions["R002"]["action"] = build("add", item="O2")
        actions["R003"]["action"] = build("add", item="O3")
        events = settle(self.w, actions, list(actions))
        self.assertEqual(events[1]["details"]["parts"], {"wood": 2})
        self.assertEqual(events[2]["details"]["parts"], START["materials"])
        self.assertEqual(set(self.w["objects"]), {"O1"})
        self.assertEqual(self.start["parts"], {})
        self.assertEqual(objects.matter(self.w), self.matter)

        before = self.w["residents"]["R001"]["energy"]
        locked = set()
        receipt = assembly.apply(self.w, "R001", build("work", tool="O1"), locked)
        self.assertIn("O1", locked)
        self.assertEqual(receipt["base_energy"], 6)
        self.assertEqual(receipt["work"], 2)
        self.assertFalse(receipt["complete"])
        self.assertEqual(self.w["residents"]["R001"]["energy"], before - receipt["energy"])
        last = assembly.apply(self.w, "R003", build("work"), locked)
        self.assertTrue(last["complete"])
        self.assertIn("B1", locked)
        self.assertEqual(engine.observation(self.w, "R002")["assemblies"]["B1"]["work"], 3)
        self.assertEqual(objects.matter(self.w), self.matter)
        with self.assertRaisesRegex(RuleError, "assembly_complete"):
            assembly.apply(self.w, "R002", build("work"), set())

    def test_conflicts_do_not_consume_stock_labor_or_tool(self):
        def rejected(actor, action, reason, locked=()):
            state = deepcopy(self.w)
            with self.assertRaisesRegex(RuleError, reason):
                assembly.apply(self.w, actor, action, set(locked))
            self.assertEqual(self.w, state)

        add = build("add", item="O2")
        rejected("R002", add, "unavailable_assembly", self.initial_locks)
        rejected("R002", add, "item_not_held", ["O2"])
        rejected("R001", add, "item_not_held")
        rejected("R001", build("add", item="O1"), "parts_mismatch")
        rejected("R001", build("work"), "missing_parts")
        self.w["objects"]["O2"]["food"] = 1
        rejected("R002", add, "empty_item_first")
        self.w["objects"]["O2"]["food"] = 0
        assembly.apply(self.w, "R002", add, set())
        rejected("R002", add, "item_not_held")
        tool = build("work", tool="O1")
        rejected("R002", tool, "item_not_held")
        rejected("R001", tool, "item_not_held", ["O1"])
        self.w["residents"]["R001"]["energy"] = 0
        rejected("R001", tool, "exhausted")
        self.w["residents"]["R003"]["site"] = "B"
        rejected("R003", build("work"), "wrong_site")

    def test_work_stops_at_installed_mass_until_more_parts_arrive(self):
        assembly.apply(self.w, "R003", build("add", item="O3"), set())
        receipt = assembly.apply(self.w, "R001", build("work", tool="O1"), set())
        self.assertEqual((receipt["work"], receipt["complete"]), (1, False))
        with self.assertRaisesRegex(RuleError, "missing_parts"):
            assembly.apply(self.w, "R002", build("work"), set())
        assembly.apply(self.w, "R002", build("add", item="O2"), set())
        final = assembly.apply(self.w, "R001", build("work", tool="O1"), set())
        self.assertTrue(final["complete"])

    def test_public_aid_requires_prior_completion_and_presence(self):
        assembly.apply(self.w, "R002", build("add", item="O2"), set())
        assembly.apply(self.w, "R003", build("add", item="O3"), set())
        assembly.apply(self.w, "R001", build("work", tool="O1"), set())
        plans = waiting(self.w, "A")
        plans["R001"]["action"] = build("work")
        plans["R002"]["action"] = {"type": "use", "device": "A", "operation": "harvest", "aid": "B1"}
        completed, early, _ = settle(self.w, plans, list(plans))
        self.assertTrue(completed["details"]["complete"])
        self.assertEqual(early["reason"], "unavailable_aid")
        frame = {"events": [completed | {"id": "E5"}, early], "population": 3, "stock": 90}
        edition, _ = daily.build([frame], use_model=False)
        self.assertEqual(edition["headline"], "B1 Field Frame 完工")
        self.assertEqual(edition["stories"][0]["refs"], ["E5"])
        plans["R001"]["action"] = {"type": "wait"}
        plans["R003"] = {"site": "B", "action": plans["R002"]["action"] | {"device": "B"}}
        _, helped, absent = settle(self.w, plans, list(plans))
        details = helped["details"]
        self.assertLess(details["energy"], details["base_energy"])
        self.assertEqual((details["qty"], details["aid"]), (4, "B1"))
        self.assertEqual(absent["reason"], "unavailable_aid")

    def test_salvage_returns_only_installed_parts_once_and_ids_are_not_reused(self):
        assembly.apply(self.w, "R002", build("add", item="O2"), set())
        action = build("dismantle")
        with self.assertRaisesRegex(RuleError, "not_authorized"):
            assembly.apply(self.w, "R002", action, set())
        self.w["residents"]["R001"]["alive"] = False
        assembly.apply(self.w, "R002", action, set())
        self.assertEqual(self.w["materials"]["A"], {"wood": 2})
        self.assertEqual(objects.matter(self.w), self.matter)
        with self.assertRaisesRegex(RuleError, "unavailable_assembly"):
            assembly.apply(self.w, "R003", action, set())
        self.assertEqual(assembly.apply(self.w, "R003", START, set())["id"], "B2")
        assembly.apply(self.w, "R003", build("dismantle", id="B2"), set())
        self.assertFalse(self.w["assemblies"])

    def test_bill_rejects_unknown_materials_impossible_quantities_and_extra_effects(self):
        assembly.validate(START | {"materials": {"wood": 2}})
        for bill in ({"wood": 1}, {"wood": 2, "food": 1}, {"wood": -2, "metal": 2},
                     {"metal": True, "wood": 1}, {"wood": 24, "metal": 1}):
            with self.subTest(bill=bill), self.assertRaisesRegex(RuleError, "invalid_materials"):
                assembly.validate(START | {"materials": bill})
        with self.assertRaisesRegex(RuleError, "invalid_arguments"):
            assembly.validate(START | {"complete": True})
