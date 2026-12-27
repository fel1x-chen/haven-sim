from copy import deepcopy
from unittest import TestCase

from haven import commons, engine
from haven.population import new_world
from haven.rules import RuleError
from tests.test_commons import record
from tests.test_society import message, say, step


def entry(frame, actor):
    return next(e for e in frame["events"] if e["kind"] == "action" and e["actor"] == actor)


class RecordSourceTests(TestCase):
    def setUp(self):
        self.w = new_world(3)

    def test_lookup_recovers_an_older_record_only_within_accessible_records(self):
        for i in range(8):
            step(self.w, R001=record("create", name=f"Note {i}", text=f"Text {i}"))
        latest = engine.observation(self.w, "R002")["commons"]
        self.assertEqual(len(latest), 6)
        self.assertNotIn("C1", latest)
        step(self.w, R002={"lookup": "C1"}, R003={"lookup": "C1", "site": "north"})
        self.assertEqual(engine.observation(self.w, "R002")["commons"]["C1"]["text"], "Text 0")
        self.assertNotIn("C1", engine.observation(self.w, "R003")["commons"])
        self.assertEqual(len(self.w["commons"]), 8)

    def test_simultaneous_copy_keeps_the_version_the_reader_saw(self):
        w = self.w
        root = message(step(w, R001={"message": say("Maybe six.")}))
        original = step(w, R001=record("create", name="Notes", text="Always six.", source=root),
                        R002={"site": "north"})
        version = entry(original, "R001")["id"]
        before = engine.observation(w, "R002")["commons"]["C1"]
        self.assertEqual((before["version"], before["day"], before["hour"]), (version, 1, 12))
        self.assertEqual(before["source"]["text"], "Maybe six.")
        revised = step(w, R001=record("write", text="Sometimes four."),
                       R002=record("create", name="Copy", text="Six.", source=version))
        self.assertEqual(entry(revised, "R001")["details"]["previous"], version)
        self.assertNotIn("source", w["commons"]["C1"])
        citation = entry(revised, "R002")["details"]["source"]
        self.assertEqual((citation["id"], citation["root"], citation["hops"]), (version, root, 2))
        self.assertEqual(citation["text"], "Always six.")
        self.assertEqual(w["commons"]["C2"]["source"], citation)
        self.assertEqual(before["text"], "Always six.")
        self.assertEqual(entry(original, "R001")["details"]["source"], before["source"])

    def test_unavailable_private_and_unknown_sources_cannot_publish_their_content(self):
        w = self.w
        harvest = {"site": "A", "action": {"type": "use", "operation": "harvest", "device": "A"}}
        first = step(w, R001=harvest, R002=record("create", name="Notes", text="Draft"))
        receipt = entry(first, "R001")["id"]
        private = step(w, R001={"message": say("Private words", channel="direct", to="R002", proof=receipt)},
                       R002={"reflection": {"note": "Private thought"}})
        note = next(e["id"] for e in private["events"] if e["kind"] == "reflection")
        for ref in (message(private), receipt, note, "E999"):
            with self.subTest(ref=ref):
                event = entry(step(w, R002=record("write", text="My claim", source=ref)), "R002")
                self.assertTrue(event["ok"])
                for shown in (event["details"], commons.visible(w, "R003")["C1"]):
                    self.assertTrue(shown["source_unavailable"])
                    self.assertNotIn("source", shown)
                    self.assertEqual(shown["text"], "My claim")
        step(w, R002=record("write", text="Nothing further"))
        self.assertNotIn("source_unavailable", w["commons"]["C1"])

    def test_only_authorized_text_edits_replace_the_version(self):
        w = self.w
        step(w, R001=record("create", name="Notes", text="Draft"))
        before = deepcopy(w["commons"]["C1"])
        edit = record("write", text="New draft", source=before["version"])
        denied = step(w, R002=edit)
        self.assertEqual(entry(denied, "R002")["reason"], "not_authorized")
        self.assertEqual(w["commons"]["C1"], before)
        step(w, R001=record("grant", resident="R002", right="write"))
        self.assertEqual(w["commons"]["C1"]["version"], before["version"])
        update = entry(step(w, R002=edit), "R002")
        current = w["commons"]["C1"]
        self.assertEqual((current["owner"], current["author"], current["version"]), ("R001", "R002", update["id"]))
        self.assertEqual(update["details"]["previous"], before["version"])

    def test_source_is_an_event_id_only_for_text(self):
        for source in ("", "C1", {"id": "E1"}, 42):
            with self.assertRaises(RuleError):
                commons.validate(record("write", text="Note", source=source)["action"])
        with self.assertRaises(RuleError):
            commons.validate(record("deposit", qty=1, source="E1")["action"])
