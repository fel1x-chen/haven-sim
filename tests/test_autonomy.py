import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import brains, daily, engine, mind, runner
from haven.archive import Archive
from haven.population import new_world


ORIGIN = {"interest": "protect time for myself", "tradeoff": "give up attention",
          "goal": "my own quiet hour", "test": "nobody present", "days": 5}
REVIEW = {"verdict": "keep", "assessment": "the square was busy", "days": 3, "ref": "E1"}
WAIT = {"site": "square", "action": {"type": "wait"}, "intent": "look around"}
USAGE = {"prompt_tokens": 20, "completion_tokens": 10}


def start(w, rid="R001"):
    with patch("haven.brains.request_json", return_value=(ORIGIN, USAGE)):
        return brains.review(engine.observation(w, rid))[0]


class PrivateAims(unittest.TestCase):
    def test_no_supplied_goal_or_access_to_crowd_during_first_choice(self):
        w = new_world(20, 17)
        self.assertTrue(all(p["goal"] == "" for p in w["residents"].values()))
        self.assertEqual(w, new_world(20, 17))
        self.assertEqual(len({tuple(p["temperament"].values()) for p in w["residents"].values()}), 20)
        with patch("haven.brains.request_json", return_value=(ORIGIN, USAGE)) as ask:
            decision, usage = brains.review(engine.observation(w, "R001"))
        self.assertEqual(decision["review_day"], 6)
        instructions, payload = ask.call_args.args
        self.assertEqual(payload.keys(), {"self"})
        self.assertEqual(payload["self"].keys(), {"name", "age", "temperament"})
        self.assertNotIn("action.type", instructions)
        self.assertNotIn("H01", instructions)
        self.assertNotIn("goal", payload["self"])
        self.assertEqual(usage, USAGE)

    def test_request_before_next_action_survives_failure_and_is_counted_once(self):
        tmp = self.enterContext(TemporaryDirectory())
        path = Path(tmp) / "review.db"
        a = Archive(path, create=True)
        self.addCleanup(a.close)
        a.initialize(new_world(1), {"mode": "deepseek", "seed": 42, "thinking": False, "autonomy": True})
        with patch("haven.brains.request_json", side_effect=[(ORIGIN, USAGE), brains.DecisionError("offline")]):
            with self.assertRaisesRegex(brains.DecisionError, "offline"):
                runner.execute(a, 1)
        self.assertEqual(a.usage()["calls"], 1)
        self.assertFalse(a.history())
        self.assertEqual(a.load()[0]["residents"]["R001"]["goal"], "")
        a.close()
        a = Archive(path)
        self.addCleanup(a.close)
        with patch("haven.brains.request_json", return_value=(WAIT | {"rethink": True}, USAGE)) as ask:
            runner.execute(a, 1)
        self.assertEqual(ask.call_count, 1)
        action_view = ask.call_args.args[1]
        self.assertEqual(action_view["self"]["goal"], ORIGIN["goal"])
        self.assertEqual(action_view["pursuit"]["test"], ORIGIN["test"])
        self.assertEqual(a.usage(), {"calls": 2, "prompt_tokens": 40, "completion_tokens": 20})
        self.assertEqual(a.history()[0]["choices"]["R001"]["pursuit"]["trigger"], "start")
        with patch("haven.brains.request_json", side_effect=[(REVIEW, USAGE), (WAIT, USAGE)]):
            runner.execute(a, 1)
        second = a.history()[1]["choices"]["R001"]
        self.assertEqual(second["pursuit"]["trigger"], "requested")
        self.assertEqual(second["pursuit"]["goal"], ORIGIN["goal"])
        self.assertEqual(second["results"], ["E1"])
        self.assertEqual(a.usage()["calls"], 4)
        self.assertFalse(a.pending())

    def test_trait_change_requires_visible_evidence_and_affects_only_later_decisions(self):
        tmp = self.enterContext(TemporaryDirectory())
        archive = Archive(Path(tmp) / "traits.db", create=True)
        self.addCleanup(archive.close)
        world = new_world(1)
        original = world["residents"]["R001"]["temperament"]["信任倾向"]
        archive.initialize(world, {"mode": "deepseek", "seed": 42, "thinking": False, "autonomy": True})
        trait = {"name": "信任倾向", "value": 11 - original}
        answers = [ORIGIN, WAIT | {"rethink": True}, REVIEW | {"trait": trait, "ref": "E90"},
                   REVIEW | {"trait": trait}, WAIT]
        with patch("haven.brains.request_json", side_effect=[(a, USAGE) for a in answers]) as ask:
            runner.execute(archive, 2)
        self.assertEqual(ask.call_count, 5)
        self.assertEqual(ask.call_args.args[1]["self"]["temperament"]["信任倾向"], trait["value"])
        self.assertEqual([f["residents"]["R001"]["temperament"]["信任倾向"] for f in archive.history()],
                         [original, trait["value"]])
        self.assertEqual(archive.load()[0]["residents"]["R001"]["temperament"]["信任倾向"], trait["value"])

    def test_private_stakes_and_feedback_are_not_shared_with_witnesses_or_the_paper(self):
        w = new_world(2)
        act = {"type": "take", "item": "food", "container": "north", "qty": 2}
        first = engine.resolve(w, {"R001": WAIT | {"site": "north", "action": act, "pursuit": start(w)},
                                   "R002": WAIT | {"site": "north"}}, 17)
        other = engine.observation(w, "R002")
        self.assertIn("take", str(other["memory"]))
        self.assertNotIn(ORIGIN["interest"], json.dumps(other))
        self.assertNotIn(ORIGIN["goal"], json.dumps(first["events"]))
        self.assertNotIn(ORIGIN["goal"], json.dumps(daily._digest([first])))
        self.assertNotIn("results", other)
        w["slot"] = "night"
        msg = {"type": "say", "channel": "local", "text": "hi"}
        engine.resolve(w, {"R001": WAIT | {"message": msg}, "R002": WAIT | {"site": "north"}}, 17)
        records = engine.observation(w, "R001")["results"]
        self.assertEqual([r["food"] for r in records], [5, 5])
        self.assertEqual(records[1]["local_others"], 0)
        self.assertEqual(records[1]["sent"], "local")
        self.assertEqual(records[1]["site"], "square")
        self.assertEqual(w["residents"]["R001"]["site"], "square")

    def test_named_contact_and_firsthand_result_survive_a_flood_of_talk(self):
        w = new_world(9)
        actor = w["residents"]["R001"]
        actor.update(pursuit={"assessment": "I want to hear from Ethan Brooks."},
                     contacts={rid: {"name": p["name"], "last_day": i, "trust": 0}
                               for i, (rid, p) in enumerate(w["residents"].items()) if rid != "R001"})
        fact = {"id": "E1", "actor": "R001", "site": "north", "action": "take",
                "day": 1, "origin": "personal", "kind": "action"}
        claims = [{"id": f"E{i}", "actor": f"R00{i}", "day": 2, "origin": "speech", "kind": "say"}
                  for i in range(2, 10)]
        actor["episodes"] = [fact, *claims]
        recall = mind.recall(w, "R001", {"R008", "R009"})
        self.assertIn("R002", recall["contacts"])
        self.assertEqual(recall["experiences"][0]["actor"], "R002")
        self.assertIn(fact, recall["experiences"])
        w.update(relationships=False, long_memory=False)
        self.assertEqual(mind.recall(w, "R001", set()), {})

    def test_only_a_known_record_can_ground_a_revision(self):
        w = new_world(2)
        f = engine.resolve(w, {"R001": WAIT | {"pursuit": start(w)}, "R002": WAIT}, 17)
        own = next(e["id"] for e in f["events"] if e["actor"] == "R001")
        unseen = next(e["id"] for e in f["events"] if e["actor"] == "R002")
        view = engine.observation(w, "R001")
        revised = REVIEW | {"verdict": "revise", "goal": "a new aim", "test": "an observable result", "ref": own}
        with patch("haven.brains.request_json", side_effect=[(revised | {"ref": unseen}, USAGE), (revised, USAGE)]) as ask:
            decision, usage = brains.review(view)
        original, correction = (call.args[1] for call in ask.call_args_list)
        self.assertEqual(correction["results"], original["results"])
        self.assertNotIn(unseen, correction["evidence_ids"])
        self.assertEqual(usage["calls"], 2)
        self.assertEqual((decision["ref"], decision["interest"]), (own, ORIGIN["interest"]))
        self.assertEqual(decision["goal"], revised["goal"])
        with patch("haven.brains.request_json", return_value=(WAIT | {"reflection": {"note": "n", "goal": "x"}}, USAGE)):
            with self.assertRaisesRegex(brains.DecisionError, "reflection.goal"):
                brains.decide(view)

    def test_failed_handling_explains_the_item_type_only_to_the_actor(self):
        w = new_world(2)
        take = {"type": "handle", "operation": "take", "item": "wood"}
        attempt = WAIT | {"site": "factory1", "action": take, "pursuit": start(w)}
        witness = WAIT | {"site": "factory1", "pursuit": start(w, "R002")}
        engine.resolve(w, {"R001": attempt, "R002": witness}, 17)
        actor = brains._payload(engine.observation(w, "R001"))
        self.assertEqual(actor["last_failure"]["ref"], actor["results"][-1][0])
        self.assertIn("wood", actor["last_failure"]["meaning"])
        self.assertNotIn("last_failure", brains._payload(engine.observation(w, "R002")))
        engine.resolve(w, {"R001": WAIT, "R002": WAIT}, 17)
        self.assertNotIn("last_failure", brains._payload(engine.observation(w, "R001")))

    def test_unavailable_operations_leave_a_receipt_without_granting_effects(self):
        w = new_world(2)
        made = {"type": "make", "name": "Tool", "materials": {"wood": 1}}
        engine.resolve(w, {"R001": WAIT | {"site": "factory1", "action": made, "pursuit": start(w)},
                           "R002": WAIT | {"site": "factory1"}}, 17)
        trial = {"type": "handle", "item": "O1", "operation": "mark"}
        with patch("haven.brains.request_json", return_value=(WAIT | {"site": "factory1", "action": trial}, USAGE)) as ask:
            choice, _ = brains.decide(engine.observation(w, "R001"))
        self.assertEqual(ask.call_count, 1)
        before = w["objects"]["O1"].copy()
        other = {"type": "use", "device": "switch", "operation": "unlisted"}
        brains._validate_action(other, "station")
        f = engine.resolve(w, {"R001": choice, "R002": WAIT | {"site": "station", "action": other}}, 17)
        self.assertEqual([e["reason"] for e in f["events"]], ["unknown_operation"] * 2)
        self.assertEqual(w["objects"]["O1"], before)
        self.assertEqual((w["lines"], engine.stock(w)), ([], 60))
        receipt = engine.observation(w, "R001")["results"][-1]
        self.assertEqual(receipt["details"], {"operation": "mark", "item": "O1"})
        self.assertEqual(receipt["reason"], "unknown_operation")
        with self.assertRaises(brains.DecisionError):
            brains._validate_action(trial | {"operation": {"mark": True}}, "factory1")

    def test_house_identifies_the_same_bed_in_promises_and_actions(self):
        w = new_world(1)
        promise = {"site": "H01", "action": {"type": "rest"}, "day": 1, "slot": "night"}
        talk = {"type": "say", "channel": "board", "text": "I will stay here.", "promise": promise}
        with patch("haven.brains.request_json", return_value=(WAIT | {"message": talk}, USAGE)):
            choice, _ = brains.decide(engine.observation(w, "R001"))
        engine.resolve(w, {"R001": choice}, 17)
        engine.resolve(w, {"R001": WAIT}, 17)
        rest = WAIT | {"site": "H01", "action": {"type": "rest", "bed": "H01"}}
        frame = engine.resolve(w, {"R001": rest}, 17)
        self.assertEqual(frame["commitments"][0]["status"], "fulfilled")

    def test_a_bad_bed_choice_settles_in_the_world(self):
        w = new_world(1)
        w["slot"] = "night"
        choice = WAIT | {"site": "square", "action": {"type": "rest"}}
        with patch("haven.brains.request_json", return_value=(choice, USAGE)) as ask:
            intent, _ = brains.decide(engine.observation(w, "R001"))
        self.assertEqual(ask.call_count, 1)
        f = engine.resolve(w, {"R001": intent}, 17)
        self.assertEqual(f["events"][0]["reason"], "invalid_bed")
        self.assertFalse(f["events"][1]["bed"])
        self.assertEqual(w["residents"]["R001"]["energy"], 85)

    def test_no_goal_and_no_automatic_reward_for_reported_completion(self):
        w = new_world(1)
        engine.resolve(w, {"R001": WAIT | {"pursuit": start(w)}}, 17)
        with patch("haven.brains.request_json", return_value=(REVIEW | {"type": "json_object", "verdict": "done"}, USAGE)):
            closed, _ = brains.review(engine.observation(w, "R001"))
        self.assertNotIn("type", closed)
        engine.resolve(w, {"R001": WAIT | {"pursuit": closed}}, 17)
        person = w["residents"]["R001"]
        self.assertEqual((person["food"], person["energy"], person["goal"]), (3, 70, ""))
        self.assertNotIn("test", person["pursuit"])
        with patch("haven.brains.request_json", side_effect=[(REVIEW | {"verdict": "done"}, USAGE), (REVIEW, USAGE)]):
            decision, usage = brains.review(engine.observation(w, "R001"))
        self.assertNotIn("goal", decision)
        self.assertEqual(usage["calls"], 2)

    def test_review_cannot_copy_its_own_evidence_type_or_deadline(self):
        w = new_world(1)
        engine.resolve(w, {"R001": WAIT | {"pursuit": start(w)}}, 17)
        answer = REVIEW | {"basis": "witness", "trigger": "failed", "day": 1, "hour": 6, "review_day": 90}
        with patch("haven.brains.request_json", return_value=(answer, USAGE)) as ask:
            review, _ = brains.review(engine.observation(w, "R001"))
        self.assertEqual(ask.call_count, 1)
        self.assertEqual((review["basis"], review["hour"], review["review_day"]), ("personal", 12, 4))
        self.assertNotIn("trigger", review)

    def test_failure_offers_review_but_quiet_time_is_not_a_failure(self):
        w = new_world(1)
        bad = WAIT | {"site": "A", "action": {"type": "take", "container": "A", "qty": 1, "item": "food"}}
        engine.resolve(w, {"R001": bad | {"pursuit": start(w)}}, 17)
        self.assertIsNone(mind.review_reason(engine.observation(w, "R001")))
        engine.resolve(w, {"R001": bad}, 17)
        view = engine.observation(w, "R001")
        self.assertEqual(mind.review_reason(view), "failed")
        with patch("haven.brains.request_json", return_value=(REVIEW, USAGE)):
            updated, _ = brains.review(view)
        engine.resolve(w, {"R001": WAIT | {"pursuit": updated}}, 17)
        self.assertIsNone(mind.review_reason(engine.observation(w, "R001")))
        for _ in range(2):
            engine.resolve(w, {"R001": WAIT}, 17)
        quiet = engine.observation(w, "R001")
        self.assertIsNone(mind.review_reason(quiet))
        self.assertEqual(mind.review_reason(quiet | {"provisioned": False}), "repeated")
        self.assertEqual(w["residents"]["R001"]["goal"], ORIGIN["goal"])
        w["day"] = 4
        self.assertEqual(mind.review_reason(engine.observation(w, "R001")), "scheduled")
