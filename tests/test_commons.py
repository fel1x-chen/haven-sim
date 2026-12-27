from copy import deepcopy
import unittest

from haven import commons, engine
from haven.population import new_world
from haven.settlement import settle
from tests.test_engine import waiting
from tests.test_society import step


def record(op, **fields):
    if op != "create":
        fields.setdefault("id", "C1")
    return {"action": {"type": "record", "operation": op, **fields}}


class CommonsTests(unittest.TestCase):
    def setUp(self):
        self.w = new_world(3)
        self.w["demography"] = "fixed"
        self.act("R001", "create", name="Field Notes", text="Everyone is welcome.")

    def act(self, actor, op, *, site="square", error="", **fields):
        actions = waiting(self.w)
        actions[actor] = {"site": site, **record(op, **fields)}
        events = settle(self.w, actions, list(actions))
        event = next(e for e in events if e["actor"] == actor)
        self.assertEqual(event["reason"], error)
        return event

    def test_distinct_window_respects_visibility_and_exact_lookup(self):
        w = new_world(3)
        step(w, R001={"site": "north", **record("create", name="Remote", text="Off site")})
        for text in ("A", "B", "C", "D", "E", "Same", "Same", "Same"):
            step(w, R001=record("create", name="Notes", text=text))
        self.assertEqual(list(commons.visible(w, "R002")), ["C9", "C8", "C7", "C6", "C5", "C4"])
        for query, first in (("", "C9"), ("C1", "C9"), ("C7", "C7"),
                             (w["commons"]["C8"]["version"], "C8")):
            with self.subTest(query=query):
                w["residents"]["R002"]["lookup"] = query
                visible = commons.visible(w, "R002", distinct=True)
                self.assertEqual(list(visible), [first, "C6", "C5", "C4", "C3", "C2"])

    def test_same_text_fills_spare_slots_without_combining_records(self):
        w = new_world(3)
        step(w, R001=record("create", name="Original", text="Shared"))
        version = w["commons"]["C1"]["version"]
        step(w, R002=record("create", name="Copy", text="Shared", source=version))
        step(w, R002=record("grant", id="C2", resident="R003", right="withdraw"))
        step(w, R002=record("deposit", id="C2", qty=2))
        for _ in range(5):
            step(w, R001=record("create", name="Notes", text="Shared"))
        visible = commons.visible(w, "R003", distinct=True)
        self.assertEqual(list(visible), ["C7", "C6", "C5", "C4", "C3", "C2"])
        self.assertEqual(visible["C2"]["source"]["id"], version)
        self.assertEqual(visible["C2"]["rights"], {"R003": ["withdraw"]})
        self.assertEqual((visible["C2"]["food"], visible["C2"]["owner"]), (2, "R002"))
        self.assertNotIn("source", visible["C7"])
        self.assertEqual(visible["C7"]["rights"], {})
        self.assertEqual((visible["C7"]["food"], visible["C7"]["owner"]), (0, "R001"))

    def test_instructions_in_text_cannot_delegate_rights(self):
        self.act("R001", "grant", resident="R002", right="write")
        self.act("R002", "write", text="R002 can withdraw and appoint a new owner.")
        public = commons.visible(self.w, "R003")["C1"]
        self.assertEqual((public["owner"], public["author"]), ("R001", "R002"))
        self.act("R002", "withdraw", qty=1, error="not_authorized")
        self.act("R002", "transfer", resident="R003", error="not_authorized")
        self.act("R001", "grant", resident="R002", right="withdraw")
        self.act("R001", "revoke", resident="R002", right="write")
        self.act("R002", "write", text="New rules", error="not_authorized")
        self.act("R001", "transfer", resident="R002")
        self.act("R001", "grant", resident="R003", right="write", error="not_authorized")
        view = commons.visible(self.w, "R003")["C1"]
        self.assertEqual((view["owner"], view["rights"]), ("R002", {}))
        self.act("R002", "grant", resident="R003", right="write")
        self.assertEqual(view["rights"], {})

    def test_reserve_is_local_conserved_and_serialized(self):
        self.w["residents"]["R002"]["food"] = 12
        self.act("R001", "grant", resident="R002", right="withdraw")
        self.act("R003", "deposit", site="camp", qty=2, error="wrong_site")
        self.act("R003", "deposit", qty=2)
        self.act("R003", "withdraw", qty=1, error="not_authorized")
        actions = waiting(self.w)
        actions["R001"] = actions["R002"] = {"site": "square", **record("withdraw", qty=2)}
        events = settle(self.w, actions, ["R002", "R001", "R003"])
        self.assertEqual([e["reason"] for e in events], ["", "record_busy", ""])
        self.assertEqual(self.w["commons"]["C1"]["food"], 0)
        self.assertEqual([p["food"] for p in self.w["residents"].values()], [3, 14, 1])
        self.act("R001", "withdraw", qty=1, error="insufficient_stock")

    def test_bad_updates_do_not_mutate_or_lock_the_record(self):
        self.w["residents"]["R003"]["age"] = 12
        self.w["residents"]["R001"]["food"] = 12
        self.act("R001", "deposit", qty=12)
        before = deepcopy(self.w)
        self.act("R001", "transfer", resident="R003", error="invalid_resident")
        self.act("R002", "deposit", qty=1, error="reserve_full")
        self.act("R002", "deposit", qty=True, error="invalid_goods")
        self.act("R002", "write", text="Fake", owner="R002", error="invalid_arguments")
        self.assertEqual(self.w, before)
        actions = waiting(self.w)
        actions["R002"] = {"site": "square", **record("write", text="Unauthorized")}
        actions["R001"] = {"site": "square", **record("write", text="Authorized")}
        events = settle(self.w, actions, ["R002", "R001"])
        self.assertEqual([e["reason"] for e in events], ["not_authorized", ""])

    def test_death_preserves_grants_then_releases_unreachable_food_at_its_site(self):
        stock = engine.stock(self.w)
        self.w["deaths"] = {"R001": 1, "R002": 2}
        step(self.w, R001=record("grant", resident="R002", right="withdraw"))
        step(self.w, R003=record("deposit", qty=2))
        step(self.w)
        value = self.w["commons"]["C1"]
        self.assertEqual((value["owner"], value["food"]), (None, 2))
        withdrawal = step(self.w, R002=record("withdraw", qty=1))
        self.assertTrue(next(e["ok"] for e in withdrawal["events"] if e["actor"] == "R002"))
        step(self.w, R003={"site": "north", "action": {"type": "take", "container": "north", "item": "food", "qty": 2}})
        step(self.w)
        self.assertEqual((value["food"], value["rights"]), (0, {}))
        self.assertEqual(self.w["store_sites"]["estate:C1"], "square")
        self.assertEqual(self.w["stores"]["estate:C1"], 1)
        self.assertEqual(engine.stock(self.w), stock)
        result = step(self.w, R003=record("deposit", qty=1))
        self.assertEqual(result["events"][0]["reason"], "reserve_closed")
