import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from haven.archive import Archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Haven 岛" / "world #1.db"

    def open_archive(self, create=False):
        archive = Archive(self.path, create=create)
        self.addCleanup(archive.close)
        return archive

    def test_open_is_non_destructive(self):
        with self.assertRaises(FileNotFoundError):
            self.open_archive()
        self.assertFalse(self.path.exists())
        db = self.open_archive(create=True)
        db.initialize({"day": 5}, {"seed": 42})
        with self.assertRaises(FileExistsError):
            self.open_archive(create=True)
        with self.assertRaises(sqlite3.IntegrityError):
            db.initialize({}, {})
        self.assertEqual(db.load(), ({"day": 5}, {"seed": 42}))

    def test_resume_partial_round_and_count_only_model_calls(self):
        db = self.open_archive(create=True)
        db.initialize({"slot": "am"}, {"seed": 17})
        usage = {"prompt_tokens": 800, "completion_tokens": 120}
        choice = {"intent": "去广场", "site": "square"}
        db.record("R001", choice, usage)
        db.close()

        db = self.open_archive()
        self.assertEqual(db.pending(), {"R001": choice})
        self.assertEqual(db.usage(), {"calls": 1, **usage})
        with self.assertRaises(sqlite3.IntegrityError):
            db.record("R001", {}, usage)
        db.record("R002", {}, {})
        db.finish({"slot": "pm"}, {"slot": "am"})
        self.assertEqual(db.pending(), {})
        db.record("R001", {}, {})
        db.finish({"slot": "night"}, {"slot": "pm"})
        db.close()

        db = self.open_archive()
        self.assertEqual(db.load(), ({"slot": "night"}, {"seed": 17}))
        self.assertEqual(db.history(), [{"slot": "am"}, {"slot": "pm"}])
        self.assertEqual(db.usage(), {"calls": 1, **usage})

    def test_incomplete_checkpoint_keeps_prior_state_and_decisions(self):
        db = self.open_archive(create=True)
        db.initialize({"day": 1}, {})
        db.record("R001", {"site": "A"}, {})
        with self.assertRaises(ValueError):
            db.finish({"day": float("nan")}, {"day": 1})
        self.assertFalse(db.history())
        self.assertEqual(db.load()[0], {"day": 1})
        self.assertEqual(db.pending(), {"R001": {"site": "A"}})
