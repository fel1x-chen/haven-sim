import json
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from haven import brains, engine, local, mind
from haven.population import new_world
from tests.test_society import message, say, step


def action(frame, actor):
    return next(e for e in frame["events"] if e["kind"] == "action" and e["actor"] == actor)


class LearningTests(TestCase):
    def test_private_feedback_keeps_attempt_conditions_across_reviews(self):
        w = new_world(2)
        aim = {"day": 1, "hour": 6, "review_day": 2, "goal": "try", "test": "result"}
        use = {"type": "use", "device": "A", "operation": "harvest"}
        step(w, R001={"site": "A", "pursuit": aim, "action": use}, R002={"site": "A", "action": use})
        step(w, R001={"site": "A", "action": use | {"device": "farms.A"}})
        step(w, R001={"site": "A", "action": use | {"aid": "missing"}, "pursuit": aim | {"hour": 20}})
        view = engine.observation(w, "R001")
        feedback = view["feedback"]
        self.assertEqual(feedback["failures"], {"unavailable_aid": 1})
        self.assertEqual(feedback["history"]["conditions"], [
            {"hour": 6, "device": "A", "results": {"ok": 1}},
            {"hour": 12, "device": "farms.A", "results": {"wrong_slot": 1}},
            {"hour": 20, "device": "A", "results": {"unavailable_aid": 1}}])
        self.assertNotIn("farms.A", json.dumps(engine.observation(w, "R002")))
        response = {"verdict": "keep", "assessment": "try again", "ref": view["results"][-1]["id"], "days": 1}
        with patch("haven.brains.request_json", return_value=(response, {})) as ask:
            brains.review(view)
            self.assertEqual(ask.call_args.args[1]["feedback"], feedback)
        w["long_memory"] = False
        self.assertNotIn("feedback", engine.observation(w, "R001"))

    def test_witnessing_publications_preserves_distinct_events_and_shared_wording(self):
        w = new_world(2)
        aim = {"day": 1, "hour": 6, "review_day": 5}
        write = {"type": "record", "operation": "create", "name": "Note", "text": "We met today"}
        original = action(step(w, R001={"action": write, "pursuit": aim}), "R001")
        quote = action(step(w, R002={"action": write | {"source": original["id"]}}), "R002")
        step(w, R001={"action": write})
        view = engine.observation(w, "R001")
        before = deepcopy(view)
        payload = brains._payload(view)
        self.assertEqual(before, view)
        self.assertEqual(payload["wording"], {"T1": write["text"]})
        self.assertEqual(json.dumps(payload).count(write["text"]), 1)
        self.assertEqual(payload["feedback"]["same_as_last_write"], 2)
        self.assertEqual(payload["feedback"]["sent"], 0)
        self.assertEqual(payload["feedback"]["trades"], 0)
        self.assertEqual(payload["commons"]["C2"]["source"]["root"], original["id"])
        self.assertEqual(mind.evidence(view)[quote["id"]]["origin"], "record")
        self.assertEqual(len(payload["commons"]), 3)
        ref = message(step(w, R001={"message": say("Did we meet?")}))
        step(w, R002={"message": say("No", reply_to=ref)})
        updated = engine.observation(w, "R001")["feedback"]
        self.assertEqual(updated["same_as_last_write"], 2)
        self.assertEqual(updated["addressed_to_me"], 1)

    def test_witness_can_try_another_method_and_remember_the_actual_cost(self):
        w = new_world(3)
        w["demography"] = "fixed"
        make = {"type": "make", "name": "Tray", "materials": {"wood": 2, "metal": 1}}
        first = step(w, R001={"site": "factory1", "action": make, "intent": "secret", "expect": "secret"},
                     R002={"site": "factory1", "pursuit": {"day": 1, "hour": 6, "review_day": 20}})
        ref = action(first, "R001")["id"]
        fields = local.response_format(engine.observation(w, "R002"))["json_schema"]["schema"]["properties"]
        self.assertEqual(fields["learn_from"]["enum"], [ref])
        self.assertIn(ref, fields["ref"]["enum"])
        trial = step(w, R002={"site": "factory3", "action": make | {"materials": {"fiber": 1}}, "learn_from": ref},
                     R001={"learn_from": ref}, R003={"site": "factory3", "learn_from": ref})
        outcome = action(trial, "R002")
        self.assertEqual(list(trial["learning"]), ["R002"])
        lesson = trial["learning"]["R002"]
        source, attempt = lesson["example"], lesson["trial"]
        self.assertEqual((source["actor"], source["origin"], source["site"]), ("R001", "witness", "factory1"))
        self.assertEqual(source["details"]["parts"], make["materials"])
        self.assertEqual((source["details"]["energy"], attempt["details"]["energy"]), (6, 2))
        self.assertEqual((attempt["site"], attempt["details"]["parts"]), ("factory3", {"fiber": 1}))
        self.assertNotIn("secret", json.dumps(lesson))
        self.assertNotIn("learning", outcome)
        self.assertNotIn("learning", mind.receipt(w, "R002", outcome["id"]))
        self.assertNotIn("learning", json.dumps(engine.observation(w, "R003")))
        learner = engine.observation(w, "R002")
        self.assertEqual(learner["results"][-1]["learning"], lesson)
        self.assertEqual(brains._payload(learner)["results"][-1][-1]["learning"], lesson)
        for _ in range(14):
            step(w)
        step(w, R002={"recall": ref})
        older = engine.observation(json.loads(json.dumps(w)), "R002")
        self.assertEqual(mind.evidence(older)[outcome["id"]]["learning"], lesson)
        self.assertIn(ref, mind.audit(older)["examples"])

    def test_only_the_receipt_recipient_can_compare_with_a_reported_harvest(self):
        w = new_world(3)
        harvest = {"site": "A", "action": {"type": "use", "operation": "harvest", "device": "A"}}
        ref = action(step(w, R001=harvest), "R001")["id"]
        claim = message(step(w, R001={"message": say("A hundred!", source=ref)}))
        step(w, R001={"message": say("Look", channel="direct", to="R002", proof=ref)})
        listener = engine.observation(w, "R002")
        outside = engine.observation(w, "R003")
        step(w)
        failed = action(step(w, R002=harvest), "R002")
        self.assertIsNone(mind.learning(listener, claim, failed))
        self.assertIsNone(mind.learning(outside, ref, failed))
        lesson = mind.learning(listener, ref, failed)
        self.assertEqual(lesson["example"]["origin"], "receipt")
        self.assertEqual(lesson["example"]["details"], {"qty": 4, "overflow": 0, "energy": 10, "base_energy": 10})
        self.assertEqual(lesson["trial"]["reason"], "wrong_slot")
        self.assertFalse(lesson["trial"]["ok"])

    def test_failed_onsite_action_reveals_no_private_method_or_explanation(self):
        w = new_world(2)
        first = step(w, R001={"action": {"type": "make", "name": "Secret", "materials": {"wood": 1}},
                              "message": say("I made it!", channel="local")})
        view = engine.observation(w, "R002")
        trial = action(step(w, R002={"site": "north", "action": {
            "type": "take", "container": "north", "qty": 1, "item": "food"}}), "R002")
        result = mind.learning(view, action(first, "R001")["id"], trial)
        self.assertEqual(result["example"], {"actor": "R001", "id": action(first, "R001")["id"],
                         "origin": "witness", "action": "make", "day": 1, "hour": 6, "site": "square", "ok": False})
        self.assertTrue(result["trial"]["ok"])

    def test_shared_build_receipt_uses_the_original_bill_and_progress(self):
        w = new_world(2)
        design = {"type": "build", "operation": "start", "name": "Press", "materials": {"wood": 1, "metal": 1}}
        first = step(w, R001={"action": design}, R002={"site": "camp"})
        ref = action(first, "R001")["id"]
        step(w, R001={"message": say("Here's the plan", proof=ref)})
        test = step(w, R002={"action": {"type": "build", "operation": "work", "id": "B1"}, "learn_from": ref})
        lesson = test["learning"]["R002"]
        example = lesson["example"]["details"]
        self.assertEqual((example["id"], example["materials"]), ("B1", design["materials"]))
        self.assertEqual((example["work"], example["complete"]), (0, False))
        self.assertEqual(lesson["trial"]["reason"], "missing_parts")
        self.assertNotIn("build", w["residents"]["R002"].get("skills", {}))

    def test_old_examples_are_bounded_relevant_and_separate_from_personal_trials(self):
        w = new_world(7)
        w.update(demography="fixed", learning=True)
        makers = {f"R00{i}": {"site": "factory1", "action": {"type": "make", "name": f"Tool{i}",
                                                             "materials": {"metal": 1}}} for i in range(2, 8)}
        step(w, R001={"site": "factory1"}, **makers)
        for _ in range(14):
            step(w)
        self.assertNotIn("examples", engine.observation(w, "R001"))
        step(w, R001={"site": "factory1"})
        w = json.loads(json.dumps(w))
        view = engine.observation(w, "R001")
        refs = mind.audit(view)["examples"]
        self.assertEqual(len(refs), 2)
        self.assertTrue(set(refs).isdisjoint(e["id"] for e in view["experiences"]))
        for ref in refs:
            self.assertEqual(mind.evidence(view)[ref]["details"]["parts"], {"metal": 1})
            self.assertEqual(mind.transmission(w, view, ref, None)["action"], "make")
        w.pop("learning")
        self.assertNotIn("examples", engine.observation(w, "R001"))
        w.update(long_memory=False, learning=True)
        self.assertNotIn("examples", engine.observation(w, "R001"))
