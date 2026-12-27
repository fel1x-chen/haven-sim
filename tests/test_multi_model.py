from contextlib import closing, redirect_stdout
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import report, runner
from haven.__main__ import main
from haven.archive import Archive
from haven.verify import fork, verify
from tests.test_models import ORIGIN, WAIT


class MultiModelTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "mixed.db"
        self.log = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, DEEPSEEK_API_KEY="test"))
        self.args = ["run", "--population", "20", "--seed", "17", "--rounds", "1", "--db", str(self.path)]
        for name in ("4b", "8b"):
            self.args += ["--local-model", name, "--local-port", "8080", "--local-count", "5"]

    def test_groups_share_an_endpoint_and_survive_resume_and_fork(self):
        by_turn = {}
        usage = {"prompt_tokens": 10, "completion_tokens": 1}

        def answer(view, *, thinking=False, local=None):
            by_turn.setdefault(view["slot"], {})[view["self"]["id"]] = (
                (local["model"], local["port"]) if local else "api")
            return WAIT, usage

        review = ORIGIN | {"day": 1, "hour": 6, "review_day": 4}
        with patch("haven.brains.review", return_value=(review, usage)), patch("haven.brains.decide", answer):
            main(self.args)
            main(["resume", "--rounds", "1", "--db", str(self.path)])
        first = by_turn["am"]
        self.assertEqual(first, by_turn["pm"])
        self.assertEqual(list(first.values()).count("api"), 10)
        for model in ("4b", "8b"):
            self.assertEqual(list(first.values()).count((model, 8080)), 5)
        branch = self.path.with_name("branch.db")
        fork(self.path, branch, 1)
        with closing(Archive(branch)) as archive:
            _, meta = archive.load()
            self.assertIsNone(runner.local_for(meta, "R021"))
            public = report._dataset(archive.history(), meta)[0]
            self.assertEqual([len(g["residents"]) for g in public["local_groups"]], [5, 5])
            self.assertTrue(all("port" not in g for g in public["local_groups"]))
        self.assertEqual(verify(self.path), (2, False))
        main(["residents", "--db", str(self.path)])
        for model in ("4b", "8b"):
            self.assertEqual(self.log.getvalue().count("本地 · " + model), 5)

    def test_incomplete_groups_fail_before_creating_an_archive(self):
        with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
            main(self.args[:-2])
        self.assertFalse(self.path.exists())
