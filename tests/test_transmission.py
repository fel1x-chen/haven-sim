import json
from unittest import TestCase

from haven import engine, mind
from haven.population import new_world
from tests.test_society import message, say, step


class TransmissionTests(TestCase):
    def test_retellings_keep_each_version_without_promoting_a_claim_to_evidence(self):
        w = new_world(3)
        diary = step(w, R001={"reflection": {"note": "Maybe dawn", "outlook": "Unshared motive"}})
        root = next(e["id"] for e in diary["events"] if e["kind"] == "reflection")
        first = message(step(w, R001={"message": say("I think dawn works", source=root)}))
        quote = w["messages"][first]["source"]
        self.assertEqual((quote["text"], quote["origin"]), ("Maybe dawn", "judgment"))
        listener = engine.observation(w, "R002")
        self.assertNotIn("Unshared motive", json.dumps(listener))
        self.assertNotIn(root, mind.evidence(listener))
        self.assertIsNone(mind.transmission(w, listener, root, None))

        second = message(step(w, R002={"message": say("It always works", source=first)}))
        w = json.loads(json.dumps(w))
        third = message(step(w, R003={"message": say("Even at noon?", source=second)}))
        self.assertEqual(w["messages"][second]["source"]["text"], "I think dawn works")
        self.assertEqual(w["messages"][third]["source"], {
            "id": second, "actor": "R002", "origin": "speech", "text": "It always works",
            "root": root, "hops": 3, "day": 1})
        self.assertEqual(mind.evidence(engine.observation(w, "R001"))[third]["origin"], "speech")

    def test_private_sources_cannot_reach_new_listeners_or_be_invented(self):
        w = new_world(3)
        source = message(step(w, R001={"message": say("Private detail", channel="direct", to="R002")}))
        reply = message(step(w, R002={"message": say("Doubtful", source=source, channel="direct", to="R001")}))
        self.assertEqual(w["messages"][reply]["source"]["text"], "Private detail")
        frame = step(w, R002={"message": say("New claim", source=reply)},
                     R003={"message": say("Guess", source=source)})
        for e in frame["events"]:
            if e["kind"] == "say":
                self.assertTrue(e["source_unavailable"])
                self.assertNotIn("source", e)
        self.assertNotIn("Private detail", json.dumps(engine.observation(w, "R003")))
        local = message(step(w, R001={"message": say("Only here", channel="local")}, R003={"site": "north"}))
        widened = message(step(w, R002={"message": say("Moving on", source=local, channel="local")}))
        self.assertTrue(w["messages"][widened]["source_unavailable"])

    def test_a_listener_can_test_a_claim_then_revise_their_own_judgment(self):
        w = new_world(2)
        harvest = {"site": "A", "action": {"type": "use", "device": "A", "operation": "harvest"}}
        first = step(w, R001=harvest | {"expect": "Private prediction"})
        origin = next(e["id"] for e in first["events"] if e["actor"] == "R001")
        claim = message(step(w, R001={"message": say("Harvest at noon", source=origin)}))
        learner = engine.observation(w, "R002")
        received = mind.evidence(learner)[claim]
        self.assertEqual(received["source"]["action"], "harvest")
        self.assertNotIn("Private prediction", json.dumps(learner))
        self.assertNotIn(origin, mind.evidence(learner))
        step(w, R002={"reflection": {"note": "Worth trying", "ref": claim}})
        note = engine.observation(w, "R002")["journal"][-1]
        self.assertEqual(note["basis"], "speech")
        step(w)
        attempt = step(w, R002=harvest)
        failed = next(e for e in attempt["events"] if e["actor"] == "R002")
        self.assertEqual(failed["reason"], "wrong_slot")
        step(w, R002={"reflection": {"note": "Noon failed", "ref": failed["id"], "revises": note["id"]}})
        old, new = engine.observation(w, "R002")["journal"]
        self.assertEqual((old["replaced_by"], new["basis"]), (new["id"], "personal"))
