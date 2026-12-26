from contextlib import closing, redirect_stdout
from copy import deepcopy
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import developer, extensions, rules
from haven.__main__ import main
from haven.archive import Archive
from haven.engine import observation, resolve
from haven.population import new_world


WAIT = {"intent": "观察", "site": "square", "action": {"type": "wait"}}
NEED = "公开登记名额，避免超额报名"
QUOTAS = {
    "name": "Quota", "description": "名额登记",
    "operations": {op: {"description": op, "inputs": {"size": "int"}} for op in ("open", "book")},
    "source": """def apply(ctx, state, op, args):
    size = args['size']
    if op == 'open' and not ctx['exists']:
        state = {'left': size, 'used': 0}
    elif op == 'book' and ctx['exists'] and state['left'] >= size:
        state['left'] -= size
        state['used'] += size
    else:
        return {'error': 'unavailable'}
    return {'state': state, 'text': 'ok'}
""",
}
PROPOSAL = {
    "decision": "build", "reason": "现有公告无法原子扣减名额。", "spec": QUOTAS,
    "tests": [
        {"actor": "R001", "operation": "open", "args": {"id": "X", "size": 2},
         "expect": {"state": {"left": 2}}},
        {"actor": "R002", "operation": "book", "args": {"id": "X", "size": 1},
         "expect": {"state": {"used": 1, "left": 1}}},
        {"actor": "R003", "operation": "book", "args": {"id": "X", "size": 2}, "expect": False},
    ],
}
USAGE = {"prompt_tokens": 70, "completion_tokens": 30}
REVIEW = {"approve": True, "reason": "no overbooking",
          "test": {"actor": "R002", "operation": "open", "args": {"id": "X", "size": 3}, "expect": False}}
RESPONSES = [(PROPOSAL, USAGE), (REVIEW, USAGE)]


class DeveloperTests(unittest.TestCase):
    def setUp(self):
        self.world = new_world(3)
        resolve(self.world, {"R001": WAIT | {"need": NEED}, "R002": WAIT | {"need": NEED + " "},
                             "R003": WAIT | {"intent": "private"}}, 123)
        self.ref, = self.world["projects"]

    def test_single_proposal_and_publication_with_no_test_records(self):
        world = self.world
        snapshot = deepcopy(world)
        with patch("haven.brains.request_json", side_effect=RESPONSES) as ask:
            developer.develop(world, self.ref)
        self.assertEqual(ask.call_args_list[0].args[1], {"need": world["projects"][self.ref]["need"], "existing": {}})
        self.assertEqual(ask.call_args.args[1]["candidate"], PROPOSAL)
        self.assertEqual(world["projects"][self.ref]["tests"][-1], REVIEW["test"])
        self.assertEqual(world["residents"], snapshot["residents"])
        self.assertEqual(world["stores"], snapshot["stores"])
        self.assertNotIn("tools", observation(world, "R001"))
        extensions.review(world, self.ref, "approved", "ok")
        self.assertNotIn("tools", observation(world, "R001"))
        world["slot"] = "am"
        extensions.publish(world)
        self.assertEqual(observation(world, "R002")["tools"]["Quota"]["records"], {})
        self.assertIn("your_request", observation(world, "R001")["tools"]["Quota"])
        self.assertNotIn("your_request", observation(world, "R003")["tools"]["Quota"])

    def test_unverified_or_unnecessary_capabilities_never_activate(self):
        invalid = deepcopy(PROPOSAL)
        invalid["spec"]["operations"]["open"]["code"] = "not executable"
        with patch("haven.brains.request_json", side_effect=[(invalid, USAGE.copy()), (invalid, USAGE.copy())]) as ask:
            developer.develop(self.world, self.ref, auto=True)
        self.assertIn("each operation", ask.call_args.args[1]["error"])
        self.assertEqual(self.world["projects"][self.ref]["stage"], "invalid")
        with self.assertRaises(ValueError):
            extensions.review(self.world, self.ref, "approved", "ok")
        with patch("haven.brains.request_json", side_effect=RESPONSES):
            developer.develop(self.world, self.ref)
        project = self.world["projects"][self.ref]
        self.assertEqual((project["stage"], len(project["attempts"])), ("proposed", 4))
        skip = {"decision": "skip", "reason": "无法强制他人交付。"}
        world = new_world(1)
        resolve(world, {"R001": WAIT | {"need": "强制他人交付"}}, 1)
        with patch("haven.brains.request_json", return_value=(skip, USAGE)):
            developer.develop(world, "E1", auto=True)
        self.assertEqual(world["projects"]["E1"]["stage"], "skipped")
        self.assertFalse(extensions.live(world))

    def test_generated_tests_must_check_actual_state_and_exercise_all_operations(self):
        for tests in (PROPOSAL["tests"][:2], PROPOSAL["tests"][::2],
                      [PROPOSAL["tests"][0] | {"expect": {"state": "wrong"}}] + PROPOSAL["tests"][1:]):
            with self.subTest(tests=tests), self.assertRaises(rules.RuleError):
                developer.check(self.world, PROPOSAL | {"tests": tests})

    def test_a_reviewer_cannot_bypass_a_failing_counterexample(self):
        review = REVIEW | {"test": REVIEW["test"] | {"expect": {"state": {"left": 3}}}}
        with patch("haven.brains.request_json", side_effect=[(PROPOSAL, USAGE), (review, USAGE)] * 2):
            developer.develop(self.world, self.ref, auto=True)
        project = self.world["projects"][self.ref]
        self.assertEqual(project["stage"], "invalid")
        self.assertIn("step 4 rejected", project["note"])
        self.assertNotIn("spec", project)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.db = Path(tmp) / "pilot.db"
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict("os.environ", {"DEEPSEEK_API_KEY": "fixture"}))
        self.choose = self.enterContext(patch("haven.brains.decide"))
        self.enterContext(patch("haven.brains.review", return_value=(
            {"interest": "test", "tradeoff": "test", "day": 1, "hour": 6, "review_day": 3}, USAGE)))
        self.generate = self.enterContext(patch("haven.brains.request_json", side_effect=RESPONSES))

    def command(self, name, *args):
        main([name, "--db", str(self.db), *args])

    def test_manual_approval_and_daily_export_across_restarts(self):
        self.choose.side_effect = [(WAIT | {"need": NEED}, USAGE), (WAIT, USAGE), (WAIT, USAGE)]
        self.command("run", "--population", "1", "--rounds", "2")
        folder = self.db.parent / "pilot-daily"
        self.assertFalse(folder.exists())
        self.command("resume", "--rounds", "1")
        paper = folder / "day-0001.md"
        content = paper.read_bytes()
        self.assertIn("世界日报", content.decode())
        with closing(Archive(self.db)) as archive:
            self.assertEqual(archive.load()[0]["projects"]["E1"]["stage"], "proposed")
        self.command("extensions", "--ref", "E1", "--approve")
        self.choose.side_effect = None
        self.choose.return_value = (WAIT | {"action": {"type": "invoke", "name": "Quota",
                                       "operation": "open", "args": {"id": "Gate", "size": 8}}}, USAGE)
        self.command("resume", "--rounds", "1")
        self.assertIn("Quota", self.choose.call_args.args[0]["tools"])
        with closing(Archive(self.db)) as archive:
            frame = archive.history()[-1]
            self.assertEqual([e.get("stage") for e in frame["events"]], ["approved", "released", None])
            self.assertEqual(frame["events"][1]["source"], QUOTAS["source"])
            self.assertEqual(frame["events"][-1]["details"]["changes"]["Gate"]["data"]["left"], 8)
        paper.unlink()
        self.command("report")
        self.assertEqual(content, paper.read_bytes())
        self.assertEqual(self.generate.call_count, 2)

    def test_auto_publish_after_one_repair_and_no_repeat_on_resume(self):
        bad = PROPOSAL | {"tests": PROPOSAL["tests"][:1]}
        self.generate.side_effect = [(bad, USAGE), *RESPONSES]
        self.choose.side_effect = [(WAIT | {"need": NEED}, USAGE)] * 3 + [(WAIT, USAGE)] * 2
        self.command("run", "--population", "1", "--extensions", "auto")
        self.command("resume", "--rounds", "1")
        self.command("resume", "--rounds", "1")
        with closing(Archive(self.db)) as archive:
            history = archive.history()
            events = [e for f in history for e in f["events"]]
            self.assertEqual([e["stage"] for e in events if e["kind"] == "extension"],
                             ["proposed", "approved", "released"])
            self.assertEqual(len({e["id"] for e in events}), len(events))
            project = archive.load()[0]["projects"]["E1"]
            self.assertEqual(project["released_day"], 2)
            self.assertEqual([a["role"] for a in project["attempts"]], ["developer", "developer", "reviewer"])
        self.assertEqual(self.generate.call_count, 3)
