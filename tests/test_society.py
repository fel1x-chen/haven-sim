from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import brains, engine, mind, runner, timing
from haven.archive import Archive
from haven.population import new_world
from tests.test_engine import waiting


WAIT = {"site": "square", "action": {"type": "wait"}}
GIVE = {"type": "give", "to": "R002", "item": "food", "qty": 1}
PROMISE = {"day": 2, "slot": "am", "site": "square", "action": GIVE}
USAGE = {"prompt_tokens": 1, "completion_tokens": 1}


def say(text, **opts):
    return {"type": "say", "channel": "board", "text": text, **opts}


def step(w, **changes):
    intents = {r: WAIT | changes.get(r, {}) for r in timing.due(w)}
    return engine.resolve(w, intents, 1)


def message(frame):
    return next(e["id"] for e in frame["events"] if e["kind"] in ("say", "respond"))


class ExperienceTests(unittest.TestCase):
    def test_one_way_contact_outlasts_proximity_without_implying_reciprocity(self):
        w = new_world(3)
        w["long_memory"] = False
        step(w, R001={"message": say("Hello", channel="direct", to="R002")})
        for _ in range(14):
            step(w, R001={"site": "north"})
        a = engine.observation(w, "R001")["contacts"]["R002"]
        b = engine.observation(w, "R002")["contacts"]["R001"]
        self.assertEqual((a["outgoing"], b["incoming"], b["trust"]), (1, 1, 0))
        self.assertNotIn("incoming", a)
        self.assertEqual(engine.observation(w, "R003")["contacts"], {})
        step(w, R002={"message": say("Hi", channel="direct", to="R001")})
        self.assertEqual(engine.observation(w, "R001")["contacts"]["R002"]["incoming"], 1)

    def test_an_unsubstantiated_rating_does_not_replace_the_actual_action(self):
        w = new_world(2)
        f = step(w, R001={"action": GIVE, "reflection": {"about": "R002", "trust": 1, "note": "no source"}},
                 R002={"receive_from": ["R001"]})
        self.assertIn("missing_evidence", [e.get("reason") for e in f["events"]])
        self.assertEqual(w["residents"]["R002"]["food"], 4)
        self.assertEqual(w["residents"]["R001"]["contacts"]["R002"]["trust"], 0)

    def test_mundane_local_talk_fades_before_a_personal_exchange(self):
        w = new_world(2)
        w["demography"] = "fixed"
        first = step(w, R001={"action": GIVE}, R002={"receive_from": ["R001"]})
        receipt = next(e["id"] for e in first["events"] if e["action"] == "give")
        old = message(step(w, R001={"message": say("old", channel="local")}))
        for i in range(80):
            step(w, R001={"message": say(str(i), channel="local")})
        episodes = w["residents"]["R002"]["episodes"]
        self.assertIn(old, [e["id"] for e in episodes])
        view = engine.observation(w, "R002")
        self.assertIn(receipt, mind.audit(view)["experiences"])
        self.assertNotIn(old, mind.audit(view)["experiences"])
        self.assertLessEqual(len(view["experiences"]), 3)
        self.assertEqual(view["contacts"]["R001"]["heard"], 81)
        self.assertEqual(view["contacts"]["R001"]["messages"], 0)
        step(w, R002={"recall": old})
        self.assertEqual(engine.observation(w, "R002")["experiences"][0]["id"], old)

    def test_old_receipt_survives_restart_while_a_listener_only_recalls_a_claim(self):
        w = new_world(3)
        first = step(w, R001={"action": GIVE}, R002={"receive_from": ["R001"]}, R003={"site": "north"})
        receipt = next(e["id"] for e in first["events"] if e.get("action") == "give")
        claim = message(step(w, R002={"message": say("I got it", channel="direct", to="R003")}))
        for _ in range(13):
            step(w, R001={"site": "north"})
        with TemporaryDirectory() as temp:
            path = Path(temp) / "test.db"
            with closing(Archive(path, create=True)) as a:
                a.initialize(w, {"seed": 1})
            with closing(Archive(path)) as a:
                w, _ = a.load()
        step(w)
        view = engine.observation(w, "R002")
        self.assertNotIn(receipt, [e["id"] for e in view["memory"]])
        self.assertIn(receipt, mind.audit(view)["experiences"])
        listener = engine.observation(w, "R003")
        self.assertEqual([(e["id"], e["origin"]) for e in listener["experiences"]], [(claim, "speech")])
        self.assertNotIn(receipt, str(listener["experiences"]))
        self.assertNotIn("R001", listener["contacts"])
        w["long_memory"] = False
        self.assertNotIn("experiences", engine.observation(w, "R002"))
        self.assertIn("R001", engine.observation(w, "R002")["contacts"])
        w["relationships"] = False
        self.assertNotIn("contacts", engine.observation(w, "R002"))
        self.assertIn("R001", w["residents"]["R002"]["contacts"])

    def test_revise_opinion_keeps_both_versions_and_does_not_grant_retroactive_credit(self):
        w = new_world(2)
        claim = message(step(w, R001={"message": say("I will give you food")}))
        doubt = {"ref": claim, "about": "R001", "note": "unsure", "trust": -1}
        second = step(w, R002={"reflection": doubt, "receive_from": ["R001"]}, R001={"action": GIVE})
        previous = next(e for e in second["events"] if e["kind"] == "reflection")
        self.assertEqual((previous["trust_now"], previous["basis"]), (-1, "speech"))
        receipt = next(e["id"] for e in second["events"] if e.get("action") == "give")
        revised = {"ref": receipt, "about": "R001", "note": "kept word", "trust": 1, "revises": previous["id"]}
        third = step(w, R002={"reflection": revised})
        update = next(e for e in third["events"] if e["kind"] == "reflection")
        self.assertEqual((update["trust_now"], update["basis"]), (0, "personal"))
        old, new = engine.observation(w, "R002")["journal"]
        self.assertEqual((old["note"], old["replaced_by"], new["revises"]), ("unsure", new["id"], old["id"]))
        self.assertNotIn("replaced_by", previous)
        self.assertEqual(engine.observation(w, "R001")["journal"], [])
        retry = step(w, R002={"reflection": revised})
        self.assertIn("invalid_revision", [e.get("reason") for e in retry["events"]])

    def test_multiple_willing_recipients_only_visible_to_observer(self):
        w = new_world(4)
        consent = {"receive_from": ["R001"]}
        f = step(w, R001={"action": GIVE}, R002=consent, R003=consent, R004=consent | {"site": "north"})
        e = next(e for e in f["events"] if e["actor"] == "R001")
        self.assertEqual(e["can_give"], {"R002": 3, "R003": 3})
        for actor in w["residents"]:
            self.assertNotIn("can_give", str(engine.observation(w, actor)))

    def test_audit_keeps_actual_inputs_through_an_interruption_and_a_short_day(self):
        w = new_world(2)
        step(w, R001={"message": say("private", channel="direct", to="R002")})
        saved = mind.audit(engine.observation(w, "R002"))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "test.db"
            with closing(Archive(path, create=True)) as a:
                a.initialize(w, {"seed": 2, "mode": "deepseek", "thinking": False})
                a.record("R002", WAIT | {"after": 2, "_input": saved | {"source": "model"}}, USAGE)
            with closing(Archive(path)) as a, patch("haven.brains.decide", return_value=(WAIT, USAGE)), \
                    patch("haven.daily.build", return_value=({}, {})) as editor:
                runner.execute(a, None, days=1)
                frames = a.history()
                self.assertEqual([f["hour"] for f in frames], [12, 14, 20])
                self.assertEqual(frames[0]["choices"]["R002"]["memory"], saved["memory"])
                self.assertEqual(frames[1]["decisions"], 1)
                self.assertEqual([f["hour"] for f in editor.call_args.args[0]], [12, 14, 20])
                self.assertEqual(a.usage()["calls"], 5)


class AgreementTests(unittest.TestCase):
    def test_new_adult_can_lookup_a_dead_authors_public_proposal_but_not_private_history(self):
        w = new_world(3)
        child = w["residents"]["R003"]
        child.update(age=17, born_day=2 - 18*365, parents=["R001", "R002"], carers=["R002"])
        w["deaths"] = {"R001": 1}
        proposal = message(step(w, R001={"message": say("First charter"),
                                         "reflection": {"note": "private opinion"}}))
        secret = message(step(w, R001={"message": say("secret charter", channel="direct", to="R002")}))
        step(w, R002={"message": {"type": "respond", "ref": proposal, "stance": "support"}})
        new_adult = engine.observation(w, "R003")
        self.assertEqual(new_adult["journal"], [])
        self.assertNotIn("charter", str(new_adult))
        step(w, R003={"lookup": "charter"})
        view = engine.observation(w, "R003")
        self.assertEqual(mind.audit(view)["bulletin"], [proposal])
        self.assertEqual(view["bulletin"][0]["origin"], "speech")
        self.assertNotIn("secret charter", str(view))
        self.assertNotIn("private opinion", str(view))
        self.assertNotIn("site", view["bulletin"][0])
        f = step(w, R003={"lookup": secret, "message": say("Revised charter", reply_to=proposal),
                          "reflection": {"ref": proposal, "note": "I read the old version"}})
        self.assertEqual(engine.observation(w, "R003")["bulletin"], [])
        self.assertEqual(child["journal"][0]["basis"], "speech")
        self.assertEqual(w["stances"][proposal], {"R002": "support"})
        self.assertNotIn(message(f), w["stances"])

    def test_suggestion_and_delegation_give_no_rights_and_promises_can_be_withdrawn(self):
        w = new_world(3)
        proposal = message(step(w, R003={"message": say("request", delegate="R001", suggested=[PROMISE])}))
        commit = {"type": "respond", "ref": proposal, "stance": "support", "promise": PROMISE}
        pledge = message(step(w, R001={"message": commit}))
        f = step(w, R001={"message": {"type": "respond", "ref": pledge, "stance": "withdraw"}})
        self.assertEqual(f["commitments"][0]["status"], "withdrawn")
        self.assertIn("R001", w["stances"][proposal])
        self.assertNotIn("reminders", engine.observation(w, "R002"))
        self.assertEqual(step(w)["commitments"], [])
        self.assertEqual([p["food"] for p in w["residents"].values()], [3, 3, 3])

    def test_explicit_promises_wake_the_author_and_compare_real_results(self):
        for action, accept, status in [(GIVE, True, "fulfilled"), (GIVE, False, "failed"),
                                        ({"type": "wait"}, True, "absent"),
                                        (GIVE | {"qty": 2}, True, "different")]:
            with self.subTest(status=status):
                w = new_world(3)
                pledge = message(step(w, R001={"message": say("promise", channel="direct", to="R002",
                                                             promise=PROMISE), "after": 120}))
                self.assertEqual(engine.observation(w, "R002")["reminders"][0]["id"], pledge)
                self.assertNotIn("reminders", engine.observation(w, "R003"))
                step(w)
                step(w)
                self.assertEqual(engine.observation(w, "R001")["wake"]["ref"], pledge)
                f = step(w, R001={"action": action}, R002={"receive_from": ["R001"] if accept else []})
                result, = f["commitments"]
                self.assertEqual((result["ref"], result["status"]), (pledge, status))
                self.assertNotIn("reminders", engine.observation(w, "R002"))

    def test_a_private_commitment_expires_on_death_without_notifying_absent_people(self):
        w = new_world(3)
        w["deaths"] = {"R001": 1}
        pledge = message(step(w, R001={"message": say("promise", channel="direct", to="R002", promise=PROMISE)}))
        step(w)
        night = step(w, R002={"site": "H01", "action": {"type": "rest", "bed": "H01"}})
        self.assertEqual(night["commitments"][0]["status"], "expired")
        self.assertEqual(w["promises"], [])
        self.assertNotIn("death", {e["kind"] for e in engine.observation(w, "R002")["memory"]})
        self.assertEqual(engine.observation(w, "R002")["reminders"][0]["id"], pledge)
        self.assertEqual(step(w)["commitments"], [])

    def test_annotations_do_not_change_the_outcome_or_consume_resources(self):
        w = new_world(2)
        silent = deepcopy(w)
        step(w, R001={"message": say("tomorrow", promise=PROMISE)})
        step(silent)
        for _ in range(3):
            left, right = step(w), step(silent)
            for key in ("stock", "lines", "residents", "order"):
                self.assertEqual(left[key], right[key])

    def test_no_fake_identity_in_a_future_action(self):
        with self.assertRaises(brains.DecisionError):
            brains._validate_message(say("x", promise=PROMISE | {"actor": "R003"}))
