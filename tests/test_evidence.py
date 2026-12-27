import json
from unittest import TestCase
from unittest.mock import patch

from haven import brains, engine, mind
from haven.population import new_world
from tests.test_society import USAGE, WAIT, say, step


class EvidenceTests(TestCase):
    def test_bad_attribution_cannot_discard_a_personal_lesson_or_change_trust(self):
        w = new_world(2)
        failed = {"site": "A", "action": {"type": "use", "device": "A", "operation": "harvest"}}
        step(w)
        frame = step(w, R001=failed)
        ref = next(e["id"] for e in frame["events"] if e["actor"] == "R001")
        view = engine.observation(w, "R001")
        for extra in ({"about": "R002", "trust": -1}, {"revises": ref}):
            answer = failed | {"reflection": {"note": "Perhaps time matters", "ref": ref, **extra}}
            with patch("haven.brains.request_json", return_value=(answer, USAGE)) as ask:
                choice, _ = brains.decide(view)
            self.assertEqual(ask.call_count, 1)
            self.assertEqual(choice["action"], failed["action"])
            branch = json.loads(json.dumps(w))
            result = step(branch, R001=choice)
            note = next(e for e in result["events"] if e["kind"] == "reflection")
            self.assertTrue(note["ok"])
            self.assertLessEqual(extra.items(), note["unapplied"].items())
            self.assertEqual((note["note"], note["ref"], note["basis"]), ("Perhaps time matters", ref, "personal"))
            self.assertTrue({"trust_now", "about", "revises"}.isdisjoint(note))
            self.assertNotIn("R002", branch["residents"]["R001"].get("contacts", {}))

    def test_returning_after_a_long_absence_recalls_a_failure_and_allows_revision(self):
        w = new_world(1, provisioned=False)
        w["demography"] = "fixed"
        aim = {"interest": "shelter", "tradeoff": "travel", "day": 1, "hour": 6, "review_day": 20}
        bed = {"site": "H01", "action": {"type": "rest", "bed": "H01"}}
        first = step(w, R001=bed | {"pursuit": aim, "expect": "I can rest here now"})
        failure = first["events"][0]["id"]
        memo = step(w, R001={"reflection": {"note": "Maybe this house is closed", "ref": failure}})
        old = memo["events"][-1]["id"]
        for _ in range(14):
            step(w, R001={"reflection": {"note": "Other business"}})

        w = json.loads(json.dumps(w))
        step(w, R001={"site": "H01"})
        view = engine.observation(w, "R001")
        self.assertEqual(view["slot"], "night")
        self.assertEqual(view["trials"][0]["expect"], "I can rest here now")
        self.assertIn(old, mind.audit(view)["journal"])
        self.assertEqual(mind.audit(view)["trials"], [failure])
        retry = bed | {"intent": "Try at night", "expect": "A bed", "ref": failure}
        with patch("haven.brains.request_json", return_value=(retry, USAGE)) as ask:
            chosen, _ = brains.decide(view)
        self.assertEqual(ask.call_count, 1)
        success = step(w, R001=chosen)["events"][0]
        self.assertTrue(success["ok"])
        view = engine.observation(w, "R001")
        self.assertEqual(view["practice"], {"latest": success["id"], "successes": 1, "failures": 1,
                                            "examples": [failure]})
        review = {"verdict": "keep", "days": 3, "ref": failure, "assessment": "Time might matter"}
        with patch("haven.brains.request_json", return_value=(review, USAGE)) as ask:
            decision, _ = brains.review(view)
        self.assertEqual(decision["basis"], "personal")
        payload = ask.call_args.args[1]
        self.assertEqual(payload["trials"][0][0], failure)
        self.assertEqual(payload["practice"], view["practice"])
        correction = {"note": "It was open at night", "revises": old, "ref": success["id"]}
        revised = step(w, R001={"reflection": correction})["events"][-1]
        self.assertTrue(revised["ok"])
        for _ in range(3):
            step(w, R001={"reflection": {"note": "Other business"}})
        step(w, R001={"site": "H01"})
        notes = mind.audit(engine.observation(w, "R001"))["journal"]
        self.assertIn(revised["id"], notes)
        self.assertNotIn(old, notes)
        w["long_memory"] = False
        self.assertTrue({"trials", "practice", "journal"}.isdisjoint(engine.observation(w, "R001")))

    def test_private_attempts_distinguish_operations_and_exclude_other_people(self):
        w = new_world(2)
        aim = {"day": 1, "hour": 6, "review_day": 5}
        make = {"type": "make", "name": "Shelf", "materials": {"wood": 1}}
        step(w, R001={"pursuit": aim, "site": "factory1", "action": make}, R002={"pursuit": aim})
        pack = {"type": "handle", "operation": "pack", "item": "O1", "qty": 1}
        packed = step(w, R001={"action": pack, "expect": "private guess"})
        record = next(e for e in packed["events"] if e["actor"] == "R001")
        self.assertNotIn("expect", mind.receipt(w, "R001", record["id"]))
        self.assertNotIn("private guess", json.dumps(engine.observation(w, "R002")))
        trial = {"action": {"type": "handle", "operation": "dismantle", "item": "O1"},
                 "expect": "private guess", "message": say("Trying it", channel="local")}
        for _ in range(2):
            frame = step(w, R001=trial)
            self.assertNotIn("private guess", json.dumps(frame))
        owner = engine.observation(w, "R001")
        self.assertEqual(owner["results"][-1]["attempt"], {"operation": "dismantle", "item": "O1"})
        self.assertEqual(owner["results"][-1]["reason"], "empty_item_first")
        self.assertEqual((owner["practice"]["successes"], owner["practice"]["failures"]), (0, 2))
        self.assertNotIn("trials", owner)
        witness = engine.observation(w, "R002")
        self.assertNotIn("practice", witness)
        for private in ("dismantle", "empty_item_first", "private guess"):
            self.assertNotIn(private, json.dumps(witness))
        for _ in range(13):
            step(w)
        step(w, R001={"recall": "dismantle"}, R002={"recall": "dismantle"})
        recalled = engine.observation(w, "R001")["experiences"][0]
        self.assertEqual(recalled["attempt"]["operation"], "dismantle")
        self.assertNotIn("dismantle", json.dumps(engine.observation(w, "R002")["experiences"]))

    def test_pack_explains_which_way_food_moved_only_to_people_with_evidence(self):
        w = new_world(3)
        step(w, R001={"site": "factory1", "action": {"type": "make", "name": "Shelf", "materials": {"wood": 1}}})
        for op, direction in (("pack", "个人存粮 → O1"), ("unpack", "O1 → 个人存粮")):
            action = {"type": "handle", "item": "O1", "operation": op, "qty": 1}
            frame = step(w, R001={"site": "camp", "action": action}, R002={"site": "camp"}, R003={"site": "north"})
            ref = next(e["id"] for e in frame["events"] if e.get("action") == "handle")
            for rid in ("R001", "R002"):
                payload = brains._payload(engine.observation(w, rid))
                self.assertIn(direction, payload["item_food_transfers"][ref])
            self.assertNotIn("item_food_transfers", brains._payload(engine.observation(w, "R003")))

    def test_local_claim_and_failed_action_remain_distinct_even_in_a_crowd(self):
        w = new_world(5)
        trial = {"type": "put", "container": "square", "item": "food", "qty": 1}
        first = step(w, R001={"action": trial, "intent": "private plan",
                              "message": say("I left the food here", channel="local")},
                     R002={"message": say("I saw it", channel="local")},
                     R003={"message": say("Let's meet", channel="local")},
                     R005={"site": "north"})
        outcome = next(e for e in first["events"] if e.get("action") == "put")
        self.assertEqual(outcome["reason"], "unknown_container")
        actor = engine.observation(w, "R001")
        self.assertNotIn("private plan", json.dumps(brains._payload(actor)))
        view = engine.observation(w, "R004")
        speech = next(e for e in view["memory"] if e["actor"] == "R001")
        self.assertEqual(speech["origin"], "speech")
        self.assertEqual(speech["onsite"], {"id": outcome["id"], "site": "square", "action": "put", "ok": False})
        self.assertIn(outcome["id"], mind.audit(view)["onsite"])
        self.assertNotIn("unknown_container", json.dumps(view))
        self.assertNotIn(speech["id"], mind.evidence(engine.observation(w, "R005")))

        note = {"note": "I believe them", "about": "R001", "trust": 1, "ref": speech["id"]}
        step(w, R004={"reflection": note}, R001={"message": say("I left the food here")})
        heard = engine.observation(w, "R005")
        self.assertNotIn(outcome["id"], mind.evidence(heard))
        self.assertNotIn("onsite", json.dumps(heard))
        listener = engine.observation(w, "R004")
        self.assertEqual(listener["contacts"]["R001"]["basis"], "speech")
        self.assertEqual(listener["contacts"]["R001"]["received"], 0)
        correction = note | {"ref": outcome["id"], "revises": listener["journal"][0]["id"],
                             "note": "The deposit failed", "trust": -1}
        step(w, R004={"reflection": correction})
        changed = engine.observation(w, "R004")
        self.assertEqual(changed["journal"][-1]["basis"], "witness")
        self.assertEqual(changed["contacts"]["R001"]["trust"], 0)

    def test_only_own_physical_receipts_can_be_disclosed_and_only_to_the_chosen_audience(self):
        w = new_world(3)
        w["demography"] = "fixed"
        first = step(w, R001={"site": "A", "intent": "private", "need": "private",
                              "action": {"type": "use", "operation": "harvest", "device": "A"}})
        ref = next(e["id"] for e in first["events"] if e.get("action") == "harvest")
        for _ in range(12):
            step(w)
        self.assertNotIn(ref, [e["id"] for e in w["residents"]["R001"]["memory"]])
        private = say("I harvested a hundred", channel="direct", to="R002", proof=ref)
        step(w, R001={"message": private}, R003={"message": say("I did it", proof=ref)})
        view = engine.observation(w, "R002")
        receipt = mind.evidence(view)[ref]
        self.assertEqual((receipt["origin"], receipt["details"]["qty"]), ("receipt", 4))
        self.assertNotIn("private", json.dumps(receipt))
        self.assertEqual(mind.audit(view)["proof"], [ref])
        forged = next(x for x in view["memory"] if x.get("text") == "I did it")
        self.assertTrue(forged["proof_unavailable"])
        self.assertNotIn("proof", forged)
        self.assertNotIn(ref, mind.evidence(engine.observation(w, "R003")))
        for i in range(16):
            step(w, R001={"message": say(str(i), channel="direct", to="R002")})
        step(w, R002={"recall": ref}, R003={"recall": ref})
        self.assertEqual(mind.evidence(engine.observation(w, "R002"))[ref]["origin"], "receipt")
        self.assertNotIn(ref, mind.evidence(engine.observation(w, "R003")))
        step(w, R002={"reflection": {"note": "I read a receipt", "ref": ref, "about": "R001"}})
        self.assertEqual(engine.observation(w, "R002")["journal"][0]["basis"], "receipt")

    def test_review_keeps_source_and_cannot_turn_speech_into_an_action(self):
        w = new_world(2)
        aim = {"interest": "time", "tradeoff": "trust", "day": 1, "hour": 6, "review_day": 4}
        step(w, R001={"pursuit": aim}, R002={"message": say("I made a new device")})
        view = engine.observation(w, "R001")
        ref = next(e["id"] for e in view["memory"] if e["kind"] == "say")
        review = {"verdict": "keep", "assessment": "I think it works", "days": 2, "ref": ref}
        with patch("haven.brains.request_json", return_value=(review, USAGE)):
            updated, _ = brains.review(view)
        self.assertEqual(updated["basis"], "speech")
        self.assertEqual(w["objects"], {})
        fake = WAIT | {"intent": "talk", "ref": "E999"}
        with patch("haven.brains.request_json", return_value=(fake, USAGE)), self.assertRaisesRegex(brains.DecisionError, "ref"):
            brains.decide(view)

    def test_a_watched_post_is_retrieved_even_after_other_posts_fill_the_window(self):
        w = new_world(9)
        others = list(w["residents"])[1:]
        first = step(w, R001={"after": 48, "watch_board": "north"},
                     **{rid: {"message": say("north" if rid == "R007" else "other")} for rid in others})
        first_post = next(e for e in first["events"] if e.get("channel") == "board")
        view = engine.observation(w, "R001")
        self.assertNotIn(first_post["id"], [e["id"] for e in view["memory"]])
        self.assertEqual(view["bulletin"][0]["id"], first_post["id"])

    def test_a_local_listener_can_recall_an_earlier_voice_in_a_busy_crowd(self):
        w = new_world(9)
        step(w, **{rid: {"message": say("here", channel="local")} for rid in list(w["residents"])[1:]})
        ref = w["residents"]["R001"]["contacts"]["R007"]["last_heard"]
        self.assertNotIn(ref, [e["id"] for e in w["residents"]["R001"]["memory"]])
        step(w, R001={"recall": ref})
        self.assertEqual(engine.observation(w, "R001")["experiences"][0]["id"], ref)

    def test_dynamic_conditions_follow_the_stable_prefix_and_each_result_is_sent_once(self):
        w = new_world(1, provisioned=False)
        aim = {"interest": "time", "tradeoff": "attention", "day": 1, "hour": 6, "review_day": 4}
        first = step(w, R001={"pursuit": aim, "intent": "unrealized thought"})
        ref = first["events"][0]["id"]
        with patch("haven.brains.request_json", return_value=(WAIT | {"intent": "watch"}, USAGE)) as ask:
            brains.decide(engine.observation(w, "R001"))
            step(w)
            w["residents"]["R001"]["food"] = 0
            brains.decide(engine.observation(w, "R001"))
        (a, before), (b, after) = [c.args for c in ask.call_args_list]
        self.assertEqual(a, b)
        self.assertLess(list(before).index("pursuit"), list(before).index("day"))
        self.assertIn("没有粮食", after["now"])
        self.assertEqual(json.dumps(before).count(f'"{ref}"'), 1)
        self.assertNotIn("unrealized thought", json.dumps(before))
