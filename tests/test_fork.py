from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from haven import engine, runner
from haven.archive import Archive
from haven.population import new_world
from haven.verify import fork, verify
from tests.test_society import USAGE, WAIT


class ForkTests(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "原档 #1.db"
        self.output = folder / "branches" / "copy.db"
        self.meta = {"mode": "deepseek", "seed": 17, "population": 1, "thinking": False, "grounded": True}
        self.source = self.enterContext(closing(Archive(self.path, create=True)))
        self.source.initialize(new_world(1, 17), self.meta)

    def test_earlier_branch_preserves_private_memory_plans_and_usage_then_resumes(self):
        later = WAIT | {"site": "north"}
        entries = [(WAIT | {"after": 4}, USAGE),
                   (WAIT | {"reflection": {"note": "remember this", "ref": "E1"}, "plan": [later]}, USAGE)]
        with patch("haven.brains.decide", side_effect=entries):
            runner.execute(self.source, 2)
        state, history, usage = self.source.load(), self.source.history(), self.source.usage()
        self.assertEqual(history[-1]["hour"], 10)
        with patch("haven.brains.request_json") as ask:
            runner.execute(self.source, 1)
            self.assertEqual(fork(self.path, self.output, 2), 2)
            with closing(Archive(self.output)) as copy:
                self.assertEqual((copy.load(), copy.history(), copy.usage()), (state, history, usage))
                self.assertFalse(copy.pending())
                runner.execute(copy, 1)
                self.assertEqual(copy.load(), self.source.load())
                self.assertEqual(verify(self.output), (3, False))
                copy.record("R001", WAIT, USAGE)
            self.assertFalse(self.source.pending())
            ask.assert_not_called()

    def test_latest_copies_extensions_without_running_code_or_pending_decisions(self):
        world, _ = self.source.load()
        world["projects"] = {"E1": {"stage": "proposed", "need": "notes"}}
        world["extension_events"] = [{"kind": "extension", "ref": "E1", "stage": "proposed"}]
        for _ in range(2):
            self.source.record("R001", WAIT, USAGE)
            self.source.finish(world, engine.resolve(world, {"R001": WAIT}, 17))
        self.source.record("R001", WAIT, USAGE)
        with self.assertRaisesRegex(ValueError, "扩展变更"):
            fork(self.path, self.output, 1)
        with patch("haven.engine.resolve") as settle:
            self.assertEqual(fork(self.path, self.output), 2)
            settle.assert_not_called()
        with closing(Archive(self.output)) as copy:
            self.assertEqual(copy.load(), self.source.load())
            self.assertEqual(copy.history(), self.source.history())
            self.assertEqual(copy.usage()["calls"], 2)
            self.assertFalse(copy.pending())
        self.assertEqual(self.source.pending(), {"R001": WAIT})

    def test_no_overwrite_or_incomplete_branch_on_invalid_turn_or_replay_mismatch(self):
        with self.assertRaises(FileExistsError):
            fork(self.path, self.path)
        with self.assertRaisesRegex(ValueError, "没有已结算"):
            fork(self.path, self.output)
        with patch("haven.brains.decide", return_value=(WAIT, USAGE)):
            runner.execute(self.source, 2)
        for turn in (0, 3):
            with self.assertRaisesRegex(ValueError, "已结算的轮次"):
                fork(self.path, self.output, turn)
        with self.source.db:
            self.source.db.execute("UPDATE state SET metadata = ?", (json.dumps(self.meta | {"grounded": False}),))
        with self.assertRaisesRegex(ValueError, "旧版存档"):
            fork(self.path, self.output, 1)
        with self.source.db:
            self.source.db.execute("UPDATE state SET metadata = ?", (json.dumps(self.meta),))
            self.source.db.execute("UPDATE decisions SET intent = ? WHERE turn = 1",
                                   (json.dumps(WAIT | {"site": "north"}),))
        with self.assertRaisesRegex(ValueError, "第 1 轮结算不符"):
            fork(self.path, self.output, 1)
        self.assertFalse(self.output.exists())
