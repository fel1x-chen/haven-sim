from copy import deepcopy
import json
import unittest

from haven import engine, extensions, objects, rules, sandbox
from haven.population import new_world
from tests.test_engine import waiting


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.world = new_world(3)
        self.project = {"need": "test tool", "stage": "released", "released_day": 1, "version": 1, "records": {},
                        "spec": {"name": "Lab", "description": "test", "source": "",
                                 "operations": {"run": {"description": "test", "inputs": {}}}}}
        self.world["projects"] = {"E0": self.project}

    def invoke(self, body, actor="R001", **fields):
        self.project["spec"]["source"] = "def apply(ctx, state, op, args):\n    " + body
        intents = waiting(self.world, "factory1")
        intents[actor]["action"] = {"type": "invoke", "name": "Lab", "operation": "run",
                                     "args": {"id": "Pool"}, **fields}
        frame = engine.resolve(self.world, intents, 1)
        return next(e for e in frame["events"] if e["kind"] == "action" and e["actor"] == actor)

    def test_vm_runs_python_and_bounds_untrusted_computation(self):
        code = "def apply(ctx, state, op, args):\n    "
        for text in ["import os", "return open('data')", "print(1)", "return ctx.__class__"]:
            with self.subTest(text=text), self.assertRaises(rules.RuleError):
                sandbox.check_source(code + text)
        for body, reason in [("while True: pass", "TimeoutError"),
                             ("return {'big':[1]*10000000}", "MemoryError"),
                             ("return {'a':'x'*19000}", "16 KiB")]:
            with self.subTest(body=body), self.assertRaisesRegex(rules.RuleError, reason):
                sandbox.run(code + body, {}, {}, "test", {})
        value = sandbox.run(code + "return {'sum':sum(x*x for x in range(5))}", {}, {}, "test", {})
        self.assertEqual(value, {"sum": 30})

    def test_no_mutating_world_or_silent_transfer_on_failed_proposal(self):
        for text, reason in [
            ("return {'state':{}, 'text':'ok','residents':{}}", "return state"),
            ("return {'state':{}, 'text':'ok','food':2}", "no_consent"),
            ("state['bad'] = 42\n    return {'error':'no'}", "tool_refused"),
            ("return {'state':{'x': 3/2}, 'text':'bad'}", "return state"),
            ("return {'state':{}, 'text':ctx['memory']}", "KeyError"),
            ("return {'state':{}, 'text':'ok','product':'Tree'}", "missing_materials")
        ]:
            with self.subTest(text=text):
                self.world["slot"] = "pm"
                result = self.invoke(text)
                self.assertFalse(result["ok"])
                self.assertIn(reason, result["reason"])
                self.assertFalse(self.project["records"])
                self.assertEqual(self.world["residents"]["R001"]["food"], 3)
                self.assertEqual(engine.stock(self.world), 90)

    def test_signed_pool_is_conserved_and_overdraft_is_atomic(self):
        self.world["residents"]["R002"]["food"] = 12
        stock = engine.stock(self.world)
        body = """state['calls'] = state.get('calls',0)+1
    return {'state':state,'text':'ok','food':ctx['food']}"""
        self.assertTrue(self.invoke(body, food=2)["ok"])
        snapshot = deepcopy(self.project["records"])
        self.assertEqual(self.invoke(body, "R002", food=-3)["reason"], "empty_reserve")
        self.assertEqual(self.project["records"], snapshot)
        self.assertTrue(self.invoke(body, "R002", food=-2)["ok"])
        self.assertEqual(self.project["records"]["Pool"], {"owner": "R001", "reserve": 0, "data": {"calls": 2}})
        self.assertEqual(engine.stock(self.world), stock)
        self.assertEqual(self.world["residents"]["R002"]["food"], 14)

    def test_verified_receipt_excludes_private_fields_and_other_actors(self):
        intents = waiting(self.world)
        intents["R001"] = {"site": "A", "intent": "secret", "need": "secret",
                            "action": {"type": "use", "operation": "harvest", "device": "A"}}
        events = engine.resolve(self.world, intents, 1)["events"]
        ref = next(e["id"] for e in events if e.get("actor") == "R001")
        body = "return {'state':ctx['proof'], 'text':'verified'}"
        self.assertEqual(self.invoke(body, "R002", proof=ref)["reason"], "unavailable_proof")
        self.assertTrue(self.invoke(body, proof=ref)["ok"])
        record = self.project["records"]["Pool"]["data"]
        self.assertNotIn("secret", json.dumps(record))
        self.assertEqual((record["id"], record["details"]["qty"]), (ref, 4))

    def test_disable_and_restore_same_code_records_and_escrow(self):
        stock = engine.stock(self.world)
        body = "return {'state':{'tag':'saved'}, 'text':'ok','food':ctx['food']}"
        self.assertTrue(self.invoke(body, food=2)["ok"])
        self.project.update(tests=[{}, {}, {}], review="checked")
        original = deepcopy(self.project["spec"])
        extensions.review(self.world, "E0", "disabling", "pause")
        while self.world["slot"] != "am":
            engine.resolve(self.world, waiting(self.world), 1)
        extensions.publish(self.world)
        self.assertEqual(extensions.live(self.world), {})
        self.assertEqual(engine.stock(self.world), stock)
        extensions.review(self.world, "E0", "enabling", "resume")
        extensions.publish(self.world)
        restored = extensions.live(self.world)["Lab"]
        self.assertEqual(restored["spec"], original)
        self.assertEqual(restored["records"]["Pool"]["reserve"], 2)
        self.assertTrue(self.invoke(body, food=-2)["ok"])
        self.assertEqual(engine.stock(self.world), stock)

    def test_material_and_account_changes_are_one_transaction(self):
        before = objects.matter(self.world)
        body = """if ctx['materials'].get('wood', 0) < 2:
        return {'error':'need more wood'}
    return {'state':{'made':1},'text':'made','product':'Wooden Box','food':ctx['food']}"""
        self.assertFalse(self.invoke(body, materials={"wood": 7, "metal": 3}, food=2)["ok"])
        self.assertEqual(self.world["residents"]["R001"]["food"], 3)
        self.assertFalse(self.project["records"])
        self.assertNotIn("skills", self.world["residents"]["R001"])
        made = self.invoke(body, materials={"wood": 2}, food=1)
        self.assertEqual(made["details"]["product"]["energy"], 4)
        self.assertEqual(self.world["residents"]["R001"]["skills"], {"make": 1})
        self.assertEqual(self.world["objects"]["O1"]["tool"], "Lab")
        self.assertEqual(self.project["records"]["Pool"]["reserve"], 1)
        self.assertEqual(objects.matter(self.world), before)
        self.assertEqual(engine.stock(self.world), 90)


class ObjectTests(unittest.TestCase):
    def test_build_pack_give_die_recover_disassemble(self):
        world = new_world(2)
        world["residents"]["R001"]["food"] = 20
        start = objects.matter(world)

        def act(actor, action, *, receive=False, site="factory1"):
            intents = waiting(world, site)
            intents[actor]["action"] = action
            if receive:
                intents["R002"]["receive_from"] = ["R001"]
            frame = engine.resolve(world, intents, 2)
            self.assertEqual(objects.matter(world), start)
            return next(e for e in frame["events"] if e["kind"] == "action" and e["actor"] == actor)

        make = {"type": "make", "name": "Frame", "materials": {"metal": 1, "wood": 1}}
        self.assertTrue(act("R001", make)["ok"])
        def handle(op, **options):
            return {"type": "handle", "item": "O1", "operation": op, **options}
        self.assertTrue(act("R001", handle("pack", qty=2))["ok"])
        gift = handle("give", to="R002")
        self.assertEqual(act("R001", gift)["reason"], "no_consent")
        self.assertTrue(act("R001", gift, receive=True)["ok"])
        self.assertEqual(act("R002", handle("dismantle"))["reason"], "empty_item_first")
        world["deaths"] = {"R002": 2}
        act("R002", {"type": "rest", "bed": "H01"}, site="H01")
        self.assertEqual(world["objects"]["O1"]["site"], "H01")
        self.assertTrue(act("R001", handle("take"), site="H01")["ok"])
        self.assertTrue(act("R001", handle("unpack", qty=2), site="H01")["ok"])
        self.assertEqual(world["residents"]["R001"]["food"], 20)
        self.assertTrue(act("R001", handle("dismantle"), site="H01")["ok"])
        self.assertEqual(world["materials"]["H01"], {"metal": 1, "wood": 1})
        self.assertEqual(world["objects"], {})

    def test_recombination_is_not_duplication(self):
        world = new_world(2)
        make = {"type": "make", "name": "Base", "materials": {"metal": 1}}
        intents = waiting(world, "factory1")
        intents["R001"]["action"] = make
        engine.resolve(world, intents, 1)
        intents["R001"]["action"] = make | {"items": ["O1", "O1"]}
        result = engine.resolve(world, intents, 1)
        self.assertIn("invalid_components", [e.get("reason") for e in result["events"]])
        intents["R001"]["action"] = make | {"items": ["O1"], "name": "Pair"}
        engine.resolve(world, intents, 1)
        self.assertEqual(list(world["objects"]), ["O2"])
        self.assertEqual(world["objects"]["O2"]["parts"], {"metal": 2})
