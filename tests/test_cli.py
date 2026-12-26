from contextlib import closing, redirect_stderr, redirect_stdout
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven.__main__ import main
from haven.archive import Archive
from haven.population import new_world


class CLITests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "岛屿 #1" / "Haven.db"
        self.log = io.StringIO()
        self.enterContext(redirect_stdout(self.log))
        self.enterContext(redirect_stderr(self.log))

    def command(self, name, *args):
        main([name, "--db", str(self.db), *args])

    def test_baseline_resume_and_offline_export(self):
        with patch("haven.__main__.os") as system, patch("haven.brains.decide") as decide:
            self.command("run", "--population", "12", "--baseline", "--fixed")
            html = self.db.with_suffix(".html")
            self.assertIn("Haven", html.read_text(encoding="utf-8"))
            self.command("resume", "--rounds", "1")
            alternate = self.db.parent / "回放.html"
            self.command("report", "--output", str(alternate))
            self.assertEqual(html.read_bytes(), alternate.read_bytes())
            decide.assert_not_called()
            system.environ.get.assert_not_called()
        with closing(Archive(self.db)) as archive:
            world, meta = archive.load()
            self.assertEqual((world["day"], world["slot"], world["demography"]), (2, "pm", "fixed"))
            self.assertEqual(meta, {"mode": "baseline", "model": "rules", "population": 12,
                                    "seed": 42, "thinking": False})
            self.assertEqual(archive.usage()["calls"], 0)
        self.assertIn("累计 4 轮", self.log.getvalue())

    def test_missing_key_does_not_create_a_paid_run(self):
        with patch("haven.__main__.os") as system, self.assertRaises(SystemExit):
            system.environ = {}
            self.command("run")
        self.assertFalse(self.db.exists())
        self.assertIn("DEEPSEEK_API_KEY", self.log.getvalue())

    def test_default_mode_records_usage_and_exports_without_a_key(self):
        action = {"intent": "观察", "site": "square", "action": {"type": "wait"}}
        usage = {"prompt_tokens": 80, "completion_tokens": 20}
        review = {"interest": "test", "tradeoff": "test", "day": 1, "hour": 6, "review_day": 3}
        with patch("haven.__main__.os") as system, patch("haven.brains.review", return_value=(review, usage)), \
                patch("haven.brains.decide", return_value=(action, usage)) as decide:
            system.environ = {"DEEPSEEK_API_KEY": "fixture"}
            self.command("run", "--population", "2", "--thinking", "--rounds", "1")
            self.assertEqual(decide.call_count, 2)
            self.assertTrue(decide.call_args.kwargs["thinking"])
            system.environ = {}
            self.command("report")
            self.assertEqual(decide.call_count, 2)
        self.assertIn("输入 320 tokens", self.log.getvalue())
        self.assertIn("输出 80 tokens", self.log.getvalue())

    def test_existing_archive_is_not_overwritten(self):
        self.command("run", "--population", "1", "--baseline")
        saved = self.db.read_bytes()
        with self.assertRaises(SystemExit):
            self.command("run", "--baseline")
        with self.assertRaises(SystemExit):
            self.command("report", "--output", str(self.db))
        self.assertEqual(self.db.read_bytes(), saved)

    def test_live_residents_read_only_the_last_committed_state_without_an_api_key(self):
        world = new_world(2)
        world["residents"]["R001"].update(goal="read in peace",
                                          pursuit={"interest": "quiet", "tradeoff": "no company"})
        with closing(Archive(self.db, create=True)) as a:
            a.initialize(world, {"model": "deepseek-flash", "thinking": True})
            a.record("R001", {"_review": {"goal": "unfinished review"}}, {})
            with patch("haven.brains.request_json") as ask, patch("haven.__main__.os") as env:
                self.command("residents")
                ask.assert_not_called()
                env.environ.get.assert_not_called()
            self.assertEqual(a.load()[0], world)
            self.assertEqual(a.pending()["R001"]["_review"]["goal"], "unfinished review")
        output = self.log.getvalue()
        for text in ("Grace Miller", "Ethan Brooks", "deepseek-flash", "思考模式", "冒险意愿",
                     "quiet", "no company", "read in peace"):
            self.assertIn(text, output)
        self.assertNotIn("unfinished review", output)
        self.assertFalse(self.db.with_suffix(".html").exists())
