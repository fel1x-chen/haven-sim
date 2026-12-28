from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from haven import brains, engine, local, runner, verify
from haven.archive import Archive
from haven.population import new_world
from tests.test_exchange import ACCEPT, OFFER
from tests.test_society import WAIT, message, say, step


AIM = {"goal": "find out", "day": 1, "hour": 6, "review_day": 5}
PICK = {"site": "A", "action": {"type": "use", "operation": "harvest", "device": "A"}}
RULE = {"idea": "I can harvest here all day", "on": "harvest", "site": "A", "predict": "success"}
SOCIAL = {"idea": "Ben will contact me", "on": "message", "predict": "contact", "who": "R002"}


class BeliefTests(TestCase):
    def setUp(self):
        self.w = new_world(3)
        self.w["demography"] = "fixed"
        step(self.w, R001=PICK | {"pursuit": AIM}, R002={"pursuit": AIM})

    def view(self):
        return engine.observation(self.w, "R001")

    def test_frozen_prediction_and_revision_follow_real_actions_only(self):
        f = step(self.w, R001=PICK | {"hypothesis": RULE})
        first = f["belief_changes"]["R001"]["anchor"]
        prior = self.view()
        belief = prior["beliefs"][first]
        self.assertEqual((belief["prior"], belief["since"]), ([1, 0], [0, 1]))
        self.assertEqual(belief["last_miss"]["result"], "wrong_slot")
        self.assertNotIn(RULE["idea"], json.dumps(f["events"]))
        self.assertNotIn(RULE["idea"], json.dumps(engine.observation(self.w, "R002")))
        revise = {"id": first, "verdict": "revise", "why": "I misjudged the timing"}
        second = RULE | {"idea": "Try the morning instead", "hour": 6, "device": "A"}
        frame = step(self.w, R001=PICK | {"reconsider": revise, "hypothesis": second})
        change = frame["belief_changes"]["R001"]
        self.assertEqual(change["evidence"]["since"], [0, 1])
        key = change["anchor"]
        self.assertEqual(list(self.view()["beliefs"]), [key])
        self.assertEqual(self.view()["beliefs"][key]["since"], [0, 0])
        self.assertEqual(prior["beliefs"][first], belief)
        self.assertNotIn("closed", f["belief_changes"]["R001"]["hypothesis"])
        step(self.w, R001=PICK | {"pursuit": AIM | {"day": 2}})
        for _ in range(15):
            step(self.w)
        latest = self.view()["beliefs"][key]
        self.assertEqual(latest["since"], [1, 0])
        self.assertEqual(latest["previous_idea"], RULE["idea"])
        self.assertEqual(self.w["residents"]["R001"]["beliefs"][first]["closed"], key)
        step(self.w, R001={"reconsider": {"id": key, "verdict": "drop", "why": "I am moving"}})
        self.assertEqual(self.view()["beliefs"], {})

    def test_social_windows_exclude_simultaneous_other_and_duplicate_contacts(self):
        text = say("Anyone?", channel="board")
        direct = say("Hi", channel="direct", to="R001")
        f = step(self.w, R001={"message": text, "hypothesis": SOCIAL}, R002={"message": direct})
        key = f["belief_changes"]["R001"]["anchor"]
        first = next(e["id"] for e in f["events"] if e["kind"] == "say" and e["actor"] == "R001")
        step(self.w, R001={"message": text}, R003={"message": direct})
        pending = self.view()["beliefs"][key]
        self.assertEqual(pending["since"], [0, 0])
        self.assertEqual(pending["pending"]["id"], first)
        reply = message(step(self.w, R002={"message": say("Yes", reply_to=first)}))
        result = self.view()["beliefs"][key]
        self.assertEqual(result["since"], [1, 0])
        self.assertEqual(result["last_match"]["signal"], reply)
        step(self.w, R001={"message": text})
        step(self.w)
        step(self.w)
        self.assertIn("pending", self.view()["beliefs"][key])
        step(self.w)
        self.assertEqual(self.view()["beliefs"][key]["since"], [1, 1])
        self.assertEqual(self.w["residents"]["R001"]["contacts"]["R002"]["trust"], 0)

    def test_a_story_and_an_offer_are_not_a_trade(self):
        make = {"type": "make", "name": "Sample", "materials": {"wood": 1}}
        step(self.w, R001={"site": "factory1", "action": make})
        rule = SOCIAL | {"idea": "A public note may lead to a sale", "on": "record", "predict": "deal"}
        record = {"type": "record", "operation": "create", "name": "Deal", "text": "Sold it today"}
        frame = step(self.w, R001={"action": record, "hypothesis": rule})
        key = frame["belief_changes"]["R001"]["anchor"]
        step(self.w, R001={"action": OFFER})
        self.assertIn("pending", self.view()["beliefs"][key])
        f = step(self.w, R002={"action": ACCEPT})
        sale = next(e for e in f["events"] if e.get("action") == "exchange")
        self.assertTrue(sale["ok"])
        self.assertEqual(self.view()["beliefs"][key]["last_match"]["signal"], sale["id"])
        self.assertNotIn(key, engine.observation(self.w, "R002").get("beliefs", {}))

    def test_personal_input_and_output_checks(self):
        step(self.w, R001={"hypothesis": RULE})
        view = self.view()
        ref, = view["beliefs"]
        props = local.response_format(view)["json_schema"]["schema"]["properties"]
        ids = props["reconsider"]["anyOf"][0]["properties"]["id"]["enum"]
        self.assertEqual(ids, [ref])
        bad = {"id": "E999", "verdict": "keep", "why": "my guess"}
        for item in ({"reconsider": bad}, {"reconsider": bad | {"id": ref, "verdict": "revise"}},
                     {"hypothesis": RULE | {"hour": True}}, {"hypothesis": RULE | {"since": [9, 0]}},
                     {"hypothesis": SOCIAL | {"who": "R001"}}, {"hypothesis": SOCIAL | {"predict": "success"}}):
            with self.assertRaises(brains.DecisionError):
                brains._validate_belief(item, view)
        with self.assertRaises(brains.DecisionError):
            brains._validate(WAIT | {"plan": [WAIT | {"hypothesis": RULE}]})
        result = WAIT | {"intent": "stay here"}
        with patch("haven.brains.request_json", return_value=(result | {"hypothesis": None, "reconsider": None}, {})) as ask:
            self.assertEqual(brains.decide(view)[0], result)
            self.assertEqual(ask.call_args.args[1]["beliefs"], view["beliefs"])
        self.w["long_memory"] = False
        self.assertNotIn("beliefs", self.view())
        with self.assertRaises(brains.DecisionError):
            brains._validate_belief({"hypothesis": RULE}, self.view())

    def test_verify_rebuilds_private_forecasts_and_checks_tampering(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "attempt.db"
        w = new_world(1, 1)
        meta = {"seed": 1, "population": 1, "mode": "deepseek", "grounded": True}
        with closing(Archive(path, create=True)) as arc:
            arc.initialize(w, meta)
            for choice in (PICK | {"pursuit": AIM}, PICK | {"hypothesis": RULE}):
                arc.record("R001", choice, {})
                arc.finish(w, engine.resolve(w, {"R001": choice}, 1))
        self.assertEqual(verify.verify(path), (2, False))
        with closing(Archive(path)) as arc:
            state, _ = arc.load()
            state["residents"]["R001"]["beliefs"].clear()
            arc.save_changes(state)
        with self.assertRaisesRegex(ValueError, "私人判断"):
            verify.verify(path)

    def test_fork_enables_hypotheses_without_changing_control_inputs(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path, branch = folder / "control.db", folder / "branch.db"
        meta = {"seed": 1, "population": 1, "mode": "deepseek", "grounded": True,
                "autonomy": True, "thinking": False}
        w = new_world(1, 1)
        with closing(Archive(path, create=True)) as control:
            control.initialize(w, meta)
            first = PICK | {"pursuit": AIM}
            control.record("R001", first, {})
            control.finish(w, engine.resolve(w, {"R001": first}, 1))
            verify.fork(path, branch, hypotheses=True)
            with closing(Archive(branch)) as experiment, patch("haven.brains.decide") as decide:
                decide.return_value = WAIT, {}
                runner.execute(control, 1)
                self.assertNotIn("beliefs", decide.call_args.args[0])
                decide.return_value = WAIT | {"hypothesis": RULE}, {}
                runner.execute(experiment, 1)
                self.assertEqual(decide.call_args.args[0]["beliefs"], {})
                self.assertNotIn("beliefs", control.load()[0]["residents"]["R001"])
                self.assertTrue(experiment.load()[1]["hypotheses"])
        self.assertEqual(verify.verify(branch), (2, False))
