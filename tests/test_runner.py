from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven.archive import Archive
from haven.brains import DecisionError
from haven.population import new_world
from haven.runner import execute


WAIT = {"intent": "等候", "site": "square", "action": {"type": "wait"}}
USAGE = {"prompt_tokens": 50, "completion_tokens": 10}


@patch("haven.runner.brains.decide")
class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("haven.runner.daily.build", return_value=({}, {})))
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "run.db"

    def start(self, world, mode="deepseek"):
        archive = Archive(self.path, create=True)
        self.addCleanup(archive.close)
        archive.initialize(world, {"seed": 1, "mode": mode, "thinking": True})
        return archive

    def test_local_baseline_and_extinction(self, decide):
        world = new_world(2)
        world["deaths"] = {"R001": 1, "R002": 1}
        archive = self.start(world, mode="baseline")
        frames = []
        execute(archive, 6, progress=frames.append)
        self.assertEqual([f["slot"] for f in frames], ["am", "pm", "night"])
        self.assertEqual(frames[-1]["population"], 0)
        self.assertEqual(frames, archive.history())
        self.assertEqual(archive.usage()["calls"], 0)
        decide.assert_not_called()

    def test_midround_failure_only_repeats_missing_decisions(self, decide):
        def partial(view, *, thinking):
            if view["self"]["id"] == "R002":
                raise DecisionError("interrupted")
            return WAIT, USAGE

        decide.side_effect = partial
        archive = self.start(new_world(2))
        with self.assertRaisesRegex(DecisionError, "interrupted"):
            execute(archive, 1, workers=2)
        self.assertEqual(archive.pending(), {"R001": WAIT})
        self.assertFalse(archive.history())
        archive.close()

        restored = Archive(self.path)
        self.addCleanup(restored.close)
        decide.reset_mock(side_effect=True)
        decide.return_value = (WAIT, USAGE)
        execute(restored, 1)
        decide.assert_called_once()
        view = decide.call_args.args[0]
        self.assertEqual(view["self"]["id"], "R002")
        self.assertEqual((view["farms"], view["capacity"], view["beds"]), (list("ABCDE"), 4, 1))
        self.assertTrue(decide.call_args.kwargs["thinking"])
        self.assertEqual(restored.usage(), {"calls": 2, "prompt_tokens": 100, "completion_tokens": 20})
        self.assertEqual(len(restored.history()), 1)
        self.assertFalse(restored.pending())

    def test_resume_preserves_old_evidence_until_the_end_of_the_round(self, decide):
        from tests.test_society import step
        world = new_world(2)
        for text in ("First", "Other", *["Same"] * 5):
            step(world, R001={"action": {"type": "record", "operation": "create", "name": "Log", "text": text}})
        archive = self.start(world)
        archive.record("R001", WAIT | {"_input": {"source": "model"}}, USAGE)
        decide.return_value = WAIT, USAGE
        execute(archive, 2)
        old, updated = archive.history()
        self.assertNotIn("distinct_records", old)
        self.assertTrue(updated["distinct_records"])
        self.assertNotIn("C1", decide.call_args_list[0].args[0]["commons"])
        self.assertIn("C1", decide.call_args_list[1].args[0]["commons"])

    def test_plan_survives_restart_but_stops_after_failed_step(self, decide):
        invalid_rest = {"site": "H01", "action": {"type": "rest", "bed": "H01"}}
        first = {**WAIT, "plan": [invalid_rest, WAIT]}
        archive = self.start(new_world(1, provisioned=False))
        decide.return_value = (first, USAGE)
        execute(archive, 1)
        archive.close()
        restored = Archive(self.path)
        self.addCleanup(restored.close)
        decide.return_value = (WAIT, USAGE)
        execute(restored, 2)
        self.assertEqual(decide.call_count, 2)
        self.assertEqual(restored.history()[1]["events"][0]["reason"], "wrong_slot")
        self.assertEqual(decide.call_args.args[0]["slot"], "night")
        self.assertEqual(first["plan"], [invalid_rest, WAIT])

    def test_private_message_only_interrupts_recipient(self, decide):
        def plan(view, *, thinking):
            intent = {**WAIT, "plan": [WAIT]}
            if view["self"]["id"] == "R002":
                intent["message"] = {"type": "say", "channel": "direct", "to": "R001", "text": "有空吗？"}
            return intent, USAGE

        decide.side_effect = plan
        archive = self.start(new_world(2))
        execute(archive, 2)
        self.assertEqual(decide.call_count, 3)
        self.assertEqual(decide.call_args.args[0]["self"]["id"], "R001")
        self.assertEqual(archive.usage()["calls"], 3)

    def test_last_meal_invalidates_remaining_plan(self, decide):
        world = new_world(1, provisioned=False)
        world["slot"] = "night"
        world["residents"]["R001"]["food"] = 1
        archive = self.start(world)
        decide.return_value = ({**WAIT, "plan": [WAIT]}, USAGE)
        execute(archive, 2)
        self.assertEqual(decide.call_count, 2)
        self.assertEqual(decide.call_args.args[0]["self"]["food"], 0)
