from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import engine
from haven.__main__ import main
from haven.archive import Archive
from haven.population import new_world
from haven.verify import verify


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.path = Path(tmp) / "岛 #1.db"
        self.log = self.enterContext(redirect_stdout(StringIO()))

    def test_replay_completed_model_rounds_without_calls_or_writes(self):
        review = {"interest": "安静", "tradeoff": "独处", "day": 1, "hour": 6, "review_day": 2}
        action = {"intent": "观察", "site": "square", "action": {"type": "wait"}, "after": 4}
        usage = {"prompt_tokens": 50, "completion_tokens": 10}
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "fixture"}), \
                patch("haven.brains.review", return_value=(review, usage)), \
                patch("haven.brains.decide", return_value=(action, usage)):
            main(["run", "--population", "1", "--rounds", "2", "--extensions", "off", "--db", str(self.path)])
        html = self.path.with_suffix(".html")
        html.unlink()
        with closing(Archive(self.path)) as archive:
            archive.record("R001", action, usage)
            state = archive.load()
            with patch.dict("os.environ", clear=True), patch("haven.brains.request_json") as ask:
                main(["verify", "--db", str(self.path)])
                ask.assert_not_called()
            self.assertEqual(archive.load(), state)
            self.assertEqual(archive.pending(), {"R001": action})
        self.assertIn("离线核对通过 · 共 2 轮", self.log.getvalue())
        self.assertNotIn("旧版存档", self.log.getvalue())
        self.assertFalse(html.exists())

    def test_baseline_identifies_first_divergent_event(self):
        main(["run", "--baseline", "--fixed", "--population", "1", "--db", str(self.path)])
        self.assertEqual(verify(self.path), (3, False))
        with closing(Archive(self.path)) as archive, archive.db:
            changed = {"site": "hospital", "action": {"type": "wait"}}
            archive.db.execute("UPDATE decisions SET intent = ? WHERE turn = 2", (json.dumps(changed),))
        with self.assertRaisesRegex(ValueError, "第 2 轮结算不符 · events"):
            verify(self.path)

    def test_only_old_archives_may_differ_in_private_reflection_outcomes(self):
        world = new_world(1, 42)
        meta = {"population": 1, "seed": 42, "mode": "deepseek"}
        action = {"site": "square", "action": {"type": "wait"}, "reflection": {"note": "闲坐片刻"}}
        with closing(Archive(self.path, create=True)) as archive:
            archive.initialize(world, meta)
            archive.record("R001", action, {})
            frame = engine.resolve(world, {"R001": action}, 42)
            frame["events"][-1].update(ok=False, reason="unknown_memory")
            archive.finish(world, frame)
        main(["verify", "--db", str(self.path)])
        self.assertIn("私人反思不核对内容与结果", self.log.getvalue())
        with closing(Archive(self.path)) as archive, archive.db:
            archive.db.execute("UPDATE state SET metadata = ?", (json.dumps(meta | {"grounded": True}),))
        with self.assertRaisesRegex(ValueError, "第 1 轮结算不符 · events"):
            verify(self.path)
