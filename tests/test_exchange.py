from copy import deepcopy
import json
from unittest import TestCase

from haven import engine, exchange
from haven.population import new_world
from haven.rules import RuleError
from haven.settlement import settle
from tests.test_engine import waiting
from tests.test_society import say, step


OFFER = {"type": "exchange", "operation": "offer", "to": "R002", "item": "O1", "qty": 2, "until": 2}
ACCEPT = {"type": "exchange", "operation": "accept", "id": "X1"}


class ExchangeTests(TestCase):
    def setUp(self):
        self.w = new_world(3)
        self.w["demography"] = "fixed"
        actions = waiting(self.w, "factory1")
        actions["R001"]["action"] = {"type": "make", "name": "Frame", "materials": {"wood": 1}}
        self.assertTrue(settle(self.w, actions, list(actions))[0]["ok"])

    def test_private_offer_can_be_accepted_later_while_seller_is_asleep(self):
        self.w["residents"]["R001"]["food"] = 12
        first = step(self.w, R001={"action": OFFER, "after": 24, "message": say("Hello", channel="local")},
                     R002={"site": "north"})
        deal = next(e for e in first["events"] if e["actor"] == "R001" and e["kind"] == "action")
        self.assertEqual(deal["details"]["status"], "open")
        self.assertEqual(exchange.visible(self.w, "R002")["X1"]["qty"], 2)
        self.assertNotIn("X1", json.dumps(engine.observation(self.w, "R003")))
        restored = json.loads(json.dumps(self.w))
        second = step(restored, R002={"action": ACCEPT})
        self.assertFalse(any(e["actor"] == "R001" for e in second["events"]))
        self.assertEqual(restored["objects"]["O1"]["holder"], "R002")
        self.assertEqual([r["food"] for r in restored["residents"].values()], [14, 1, 3])
        self.assertFalse(exchange.visible(restored, "R002"))
        self.assertEqual(deal["details"]["status"], "open")
        self.assertNotIn("X1", json.dumps(engine.observation(restored, "R003")))

    def test_product_size_does_not_limit_what_a_buyer_can_own(self):
        def buyer_action(action):
            intents = waiting(self.w, "factory1")
            intents["R002"]["action"] = action
            return settle(self.w, intents, list(intents))[1]

        make = {"type": "make", "name": "Table", "materials": {"metal": 8}}
        self.assertTrue(buyer_action(make)["ok"])
        step(self.w, R001={"action": OFFER})
        self.assertTrue(buyer_action(ACCEPT)["ok"])
        self.assertTrue(buyer_action(make | {"materials": {"wood": 1}})["ok"])
        for op in ("drop", "take"):
            self.assertTrue(buyer_action({"type": "handle", "operation": op, "item": "O1"})["ok"])
        oversized = {"type": "make", "name": "Cabinet", "items": ["O1", "O2"]}
        self.assertEqual(buyer_action(oversized)["reason"], "item_too_large")
        view = engine.observation(self.w, "R002")
        self.assertNotIn("carried_weight", view)
        self.assertEqual(set(view["objects"]), {"O1", "O2", "O3"})
        self.assertEqual(view["objects"]["O2"]["capacity"], 16)

    def test_only_participants_recall_the_sale_without_counting_gifts_or_trust(self):
        step(self.w, R001={"action": OFFER})
        self.assertEqual(engine.observation(self.w, "R002")["contacts"], {})
        frame = step(self.w, R002={"action": ACCEPT})
        ref = next(e["id"] for e in frame["events"] if e.get("action") == "exchange")
        for _ in range(14):
            step(self.w, R001={"site": "north"})
        snapshot = deepcopy(self.w)
        for actor, other in (("R001", "R002"), ("R002", "R001")):
            view = engine.observation(self.w, actor)
            self.assertNotIn(ref, [e["id"] for e in view["memory"]])
            bond = view["contacts"][other]
            self.assertEqual((bond["trades"], bond["given"], bond["received"], bond["trust"]), (1, 0, 0, 0))
            self.assertEqual(bond["recent_trades"], [
                {"id": "X1", "seller": "R001", "buyer": "R002", "item": "O1", "name": "Frame", "qty": 2,
                 "operation": "accept", "status": "settled", "ref": ref, "day": 1}])
        self.assertEqual(engine.observation(self.w, "R003")["contacts"], {})
        self.assertEqual(self.w, snapshot)
        self.w["long_memory"] = False
        self.assertEqual(engine.observation(self.w, "R001")["contacts"], {})

    def test_credit_is_not_auto_collected_and_may_be_repaid_once_after_due_date(self):
        step(self.w, R001={"action": OFFER | {"due": 3}})
        step(self.w, R002={"action": ACCEPT})
        self.assertEqual(self.w["objects"]["O1"]["holder"], "R002")
        self.assertEqual([r["food"] for r in self.w["residents"].values()], [3, 3, 3])
        self.w["day"], self.w["slot"] = 4, "am"
        self.assertTrue(exchange.visible(self.w, "R001")["X1"]["overdue"])
        owed = engine.observation(self.w, "R001")["contacts"]["R002"]["recent_trades"][0]
        self.assertEqual((owed["status"], owed["due"]), ("owed", 3))
        step(self.w, R002={"action": {"type": "handle", "operation": "drop", "item": "O1"}})
        self.assertEqual(exchange.visible(self.w, "R002")["X1"]["status"], "owed")
        repay = ACCEPT | {"operation": "repay"}
        step(self.w, R002={"action": repay})
        self.assertEqual([r["food"] for r in self.w["residents"].values()], [5, 1, 3])
        self.assertFalse(self.w["exchanges"])
        receipt = step(self.w, R002={"action": repay})
        event = next(e for e in receipt["events"] if e.get("action") == "exchange")
        self.assertEqual(event["reason"], "unavailable_exchange")
        for actor, other in (("R001", "R002"), ("R002", "R001")):
            bond = engine.observation(self.w, actor)["contacts"][other]
            self.assertEqual(bond["trades"], 1)
            paid, = bond["recent_trades"]
            self.assertEqual((paid["operation"], paid["status"], paid["due"], paid["day"]),
                             ("repay", "settled", 3, 4))

    def test_guessed_ids_revocation_and_competing_buyers(self):
        actions = waiting(self.w)
        actions["R001"]["action"] = OFFER
        actions["R002"]["action"] = ACCEPT
        self.assertEqual(settle(self.w, actions, list(actions))[1]["reason"], "unavailable_exchange")
        actions["R001"]["action"] = ACCEPT | {"operation": "cancel"}
        branch = deepcopy(self.w)
        self.assertEqual(settle(branch, actions, list(reversed(actions)))[1]["reason"], "unavailable_exchange")
        self.assertFalse(branch["exchanges"])
        step(self.w, R001={"action": OFFER | {"to": "R003"}}, R003={"action": ACCEPT})
        self.assertEqual(self.w["objects"]["O1"]["holder"], "R001")
        contenders = waiting(self.w)
        contenders["R002"]["action"] = ACCEPT
        contenders["R003"]["action"] = ACCEPT | {"id": "X2"}
        results = settle(self.w, contenders, ["R003", "R002", "R001"])
        self.assertEqual([e["ok"] for e in results], [True, False, True])
        self.assertEqual(self.w["objects"]["O1"]["holder"], "R003")
        self.assertEqual([r["food"] for r in self.w["residents"].values()], [5, 3, 1])
        self.assertFalse(self.w["exchanges"])

    def test_missing_funds_or_changed_goods_cannot_settle_one_leg(self):
        step(self.w, R001={"action": OFFER})
        for reason in ("bag_full", "insufficient_food", "recipient_absent", "unavailable_exchange"):
            with self.subTest(reason=reason):
                w = deepcopy(self.w)
                people = w["residents"]
                actions = waiting(w)
                actions["R002"]["action"] = ACCEPT
                if reason == "bag_full":
                    w.pop("provisioned")
                    people["R001"]["food"] = 11
                if reason == "insufficient_food":
                    people["R002"]["food"] = 1
                    actions["R003"]["action"] = {"type": "give", "to": "R002", "item": "food", "qty": 1}
                    actions["R002"]["receive_from"] = ["R003"]
                if reason == "recipient_absent":
                    actions["R001"]["site"] = "camp"
                if reason == "unavailable_exchange":
                    actions["R001"]["action"] = {"type": "handle", "operation": "pack", "item": "O1", "qty": 1}
                before = engine.stock(w)
                events = settle(w, actions, list(actions))
                self.assertEqual(events[1]["reason"], reason)
                self.assertEqual(engine.stock(w), before)
                self.assertEqual(w["objects"]["O1"]["holder"], "R001")
                self.assertEqual(people["R002"]["food"], 2 if reason == "insufficient_food" else 3)

    def test_offers_require_specific_terms_and_expire(self):
        for invalid in (OFFER | {"qty": True}, OFFER | {"due": 2}, ACCEPT | {"qty": 1}):
            with self.assertRaises(RuleError):
                exchange.validate(invalid)
        step(self.w, R001={"action": OFFER})
        self.w["day"] = 3
        self.assertFalse(exchange.visible(self.w, "R001"))
        step(self.w, R002={"action": ACCEPT})
        self.assertEqual(self.w["objects"]["O1"]["holder"], "R001")
