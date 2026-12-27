from copy import deepcopy
import unittest

from haven import developer, engine, objects, program, rules
from haven.population import active_ids, new_world
from tests.test_society import step


SPEC = {
    "name": "Measure", "description": "Build a two-portion dispenser",
    "operations": {op: {"description": op, "inputs": {}} for op in ("build", "load", "serve")},
    "source": """def apply(ctx, state, op, args):
    if op == 'build':
        return {'state': {}, 'product': 'Measure Box', 'text': 'ready'}
    box = ctx['device']
    if not box or box['name'] != 'Measure Box':
        return {'error': 'missing box'}
    qty = ctx['pack']
    if op == 'serve':
        if qty != -1 or not box['food']:
            return {'error': 'serve one at a time'}
    elif qty != box['capacity'] - box['food']:
        return {'error': 'load to capacity'}
    return {'state': {'item': box['id'], 'operator': box['holder']}, 'pack': qty, 'text': 'measured'}
""",
}


def use(op, **fields):
    return {"site": "factory1", "action": {"type": "invoke", "name": "Measure", "operation": op,
                                          "args": {"id": "test"}, **fields}}


class InventionTests(unittest.TestCase):
    def setUp(self):
        self.w = new_world(2)
        self.project = {"stage": "released", "version": 1, "released_day": 1, "records": {}, "spec": deepcopy(SPEC)}
        self.w["projects"] = {"E0": self.project}
        step(self.w, R001=use("build", materials={"wood": 1}))

    def test_sandbox_controls_measured_output_and_use_follows_the_box(self):
        self.w["residents"]["R002"]["food"] = 12
        stock, matter = engine.stock(self.w), objects.matter(self.w)
        step(self.w, R001=use("load", device="O1", pack=2))
        gift = {"type": "handle", "item": "O1", "operation": "give", "to": "R002"}
        step(self.w, R001={"action": gift}, R002={"receive_from": ["R001"]})
        self.assertEqual(self.w["objects"]["O1"]["holder"], "R002")
        serve = use("serve", device="O1", pack=-1)
        refused = step(self.w, R001=serve, R002=use("serve", device="O1", pack=-2))
        self.assertEqual({e["reason"] for e in refused["events"]}, {"item_not_held", "tool_refused"})
        self.assertEqual(self.w["objects"]["O1"]["food"], 2)
        served = step(self.w, R002=serve)
        result = next(e for e in served["events"] if e["actor"] == "R002")
        self.assertEqual(result["details"]["device_food"], 1)
        self.assertEqual(self.project["records"]["test"]["data"], {"item": "O1", "operator": "R002"})
        self.assertEqual(self.w["residents"]["R002"]["food"], 13)
        self.assertEqual((engine.stock(self.w), objects.matter(self.w)), (stock, matter))

    def test_unconsented_or_oversized_transfers_cannot_change_a_device_or_its_record(self):
        action = use("load", device="O1", pack=2)["action"]
        for changes, returned, reason in [
            ({"items": ["O1"]}, 2, "invalid_components"),
            ({"pack": True}, 1, "invalid_goods"),
            ({}, 1, "no_consent"),
            ({"pack": 3}, 3, "item_capacity"),
            ({"pack": -1}, -1, "item_capacity"),
            ({"food": 2}, 2, "insufficient_food"),
        ]:
            self.project["spec"]["source"] = f"""def apply(ctx, state, op, args):
    ctx['device']['capacity'] = 99
    return {{'state': {{'forged': True}}, 'text': 'done', 'food': ctx['food'], 'pack': {returned}}}
"""
            before = deepcopy(self.w)
            with self.subTest(changes=changes), self.assertRaisesRegex(rules.RuleError, reason):
                program.apply(self.w, self.project, "R001", action | changes, active_ids(self.w), {}, set())
            self.assertEqual(self.w, before)

    def test_locked_or_unrelated_device_is_unavailable(self):
        action = use("load", device="O1", pack=2)["action"]
        for locked, tool, error in [({"O1"}, "Measure", "item_not_held"), (set(), "Other", "wrong_device")]:
            self.w["objects"]["O1"]["tool"] = tool
            with self.assertRaisesRegex(rules.RuleError, error):
                program.apply(self.w, self.project, "R001", action, active_ids(self.w), {}, locked)

    def test_developer_checks_real_device_inventory(self):
        tests = [
            {"operation": "build", "materials": {"wood": 1}, "expect": {"product": "Measure Box"}},
            {"operation": "load", "device": "O1", "pack": 2, "expect": {"device_food": 2}},
            {"operation": "serve", "device": "O1", "pack": -2, "expect": False},
            {"operation": "serve", "device": "O1", "pack": -1, "expect": {"device_food": 1}},
        ]
        for item in tests:
            item.update(actor="R001", site="factory1", args={"id": "trial"})
        result = developer._examples(SPEC, tests)
        self.assertEqual(result["food"]["R001"], 2)
        tests[-1]["expect"]["device_food"] = 2
        with self.assertRaisesRegex(rules.RuleError, "step 4"):
            developer._examples(SPEC, tests)
