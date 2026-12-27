from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from haven import brains, engine, local, mind, report
from haven.archive import Archive
from haven.population import new_world
from haven.verify import fork, verify
from tests.test_commons import record
from tests.test_society import USAGE, WAIT, message, say, step


def event(frame, actor, kind="action"):
    return next(e for e in frame["events"] if e["actor"] == actor and e["kind"] == kind)


HARVEST = {"site": "A", "action": {"type": "use", "operation": "harvest", "device": "A"}}


class InquiryTests(TestCase):
    def test_independent_judgments_and_a_failed_check_can_revise_the_exact_claim(self):
        w = new_world(3)
        first = step(w, R001=record("create", name="Notes", text="Noon works."), R002={"site": "north"})
        ref = event(first, "R001")["id"]
        judgment = {"ref": ref, "about": "R001", "note": "Seems plausible.", "trust": 1}
        frame = step(w, R001=record("write", text="Try another time."),
                     R002=HARVEST | {"check": ref, "expect": "Six", "reflection": judgment},
                     R003={"reflection": judgment | {"note": "Unclear.", "trust": 0}})
        trial = event(frame, "R002")
        old = event(frame, "R002", "reflection")
        check = frame["checks"]["R002"]
        self.assertEqual((check["claim"]["text"], check["expect"]), ("Noon works.", "Six"))
        self.assertEqual((check["trial"]["id"], check["trial"]["reason"]), (trial["id"], "wrong_slot"))
        self.assertEqual(old["basis"], "record")
        self.assertEqual(w["residents"]["R002"]["contacts"]["R001"]["trust"], 1)
        self.assertEqual(w["residents"]["R003"]["contacts"]["R001"]["trust"], 0)
        self.assertNotIn("check", trial)
        check["claim"]["text"] = "Observer edit"
        view = engine.observation(w, "R002")
        revision = {"ref": trial["id"], "about": "R001", "revises": old["id"],
                    "note": "Noon failed here.", "trust": -1}
        self.assertEqual(mind.evidence(view)[ref]["text"], "Noon works.")
        self.assertEqual(view["commons"]["C1"]["text"], "Try another time.")
        with patch("haven.brains.request_json", return_value=(WAIT | {"reflection": revision}, USAGE)):
            decision, _ = brains.decide(view)
        revised = event(step(w, R002=decision), "R002", "reflection")
        self.assertTrue(revised["ok"])
        self.assertEqual((revised["basis"], revised["trust_now"]), ("personal", 0))
        self.assertEqual(w["residents"]["R002"]["journal"][0]["replaced_by"], revised["id"])
        self.assertNotIn("replaced_by", w["residents"]["R003"]["journal"][0])

    def test_another_statement_by_the_same_author_cannot_justify_a_trust_revision(self):
        w = new_world(2)
        a = message(step(w, R001={"message": say("Noon works.")}))
        second = step(w, R001={"message": say("Night works.")},
                      R002={"reflection": {"about": "R001", "note": "Maybe.", "ref": a}})
        attempt = step(w, R002=HARVEST | {"check": message(second)})
        revision = {"note": "Noon failed.", "ref": event(attempt, "R002")["id"], "about": "R001",
                    "revises": event(second, "R002", "reflection")["id"], "trust": -1}
        self.assertEqual(mind.note_source(engine.observation(w, "R002"), revision)[1], "not_involved")

    def test_private_speech_stays_private_even_when_the_test_is_a_public_record(self):
        w = new_world(3)
        secret = message(step(w, R001={"message": say("Private claim", channel="direct", to="R002")}))
        trial = step(w, R002=record("create", name="Attempt", text="Testing.") | {"check": secret},
                     R003={"check": secret})
        self.assertEqual(list(trial["checks"]), ["R002"])
        ref = event(trial, "R002")["id"]
        view = engine.observation(w, "R002")
        self.assertEqual(mind.evidence(view)[ref]["check"]["id"], secret)
        self.assertNotIn("Private claim", json.dumps(engine.observation(w, "R003")))
        update = step(w, R002={"reflection": {"note": "It worked.", "ref": ref}})
        self.assertEqual(event(update, "R002", "reflection")["claim"]["id"], secret)
        for _ in range(14):
            step(w)
        w = json.loads(json.dumps(w))
        view = engine.observation(w, "R002")
        self.assertIn(secret, mind.audit(view)["claims"])
        self.assertIsNone(mind.transmission(w, view, secret, None))
        self.assertNotIn(secret, mind.evidence(engine.observation(w, "R003")))

    def test_uncredited_words_do_not_imply_authorship_or_grant_original_access(self):
        w = new_world(3)
        initial = step(w, R001=record("create", name="E999", text="Today I saw six."),
                       R002={"site": "north"}, R003={"site": "south"})
        ref = event(initial, "R001")["id"]
        view = engine.observation(w, "R002")
        self.assertEqual(mind.audit(view)["records"], [ref])
        self.assertNotIn("E999", mind.evidence(view))
        schema = local.response_format(view)["json_schema"]["schema"]["properties"]
        self.assertEqual(schema["check"]["enum"], [ref])
        self.assertNotIn("learn_from", schema)
        frame = step(w, R002=record("create", name="Notes", text="I saw six."),
                     R001=record("write", text="I saw four."), R003={"site": "south"})
        details = event(frame, "R002")["details"]
        self.assertEqual(details["also_in"], [ref])
        self.assertNotIn("source", details)
        self.assertNotIn(ref, mind.evidence(engine.observation(w, "R003")))
        step(w, R002=record("write", id="C2", text="Maybe five."))
        self.assertNotIn("also_in", w["commons"]["C2"])

    def test_checks_replay_and_branch_without_models(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path, branch = folder / "world.db", folder / "branch.db"
        meta = {"mode": "baseline", "population": 2, "model": "baseline", "seed": 17}
        world = new_world(2, 17)
        with closing(Archive(path, create=True)) as db:
            db.initialize(world, meta)
            for turn in range(3):
                intents = {"R001": WAIT, "R002": WAIT}
                if turn == 0:
                    intents["R001"] = WAIT | record("create", name="Notes", text="Noon.")
                if turn == 1:
                    intents["R002"] = HARVEST | {"check": version}
                for actor, intent in intents.items():
                    db.record(actor, intent, {})
                frame = engine.resolve(world, intents, 17)
                if turn == 0:
                    version = event(frame, "R001")["id"]
                db.finish(world, frame)
            self.assertEqual(verify(path), (3, False))
            self.assertIn("R002", report._dataset(db.history(), meta)[1][1]["checks"])
            fork(path, branch, 2)
            with db.db:
                db.db.execute("UPDATE frames SET frame=json_set(frame, '$.checks', json('{}')) WHERE turn=2")
            with self.assertRaisesRegex(ValueError, "checks"):
                verify(path)
        with closing(Archive(branch)) as copy:
            restored, _ = copy.load()
            self.assertIn(version, mind.audit(engine.observation(restored, "R002"))["claims"])
            self.assertEqual(verify(branch), (2, False))
            restored["commons"]["C1"]["version"] = "E999"
            copy.save_changes(restored)
            with self.assertRaisesRegex(ValueError, "公开记录"):
                verify(branch)
