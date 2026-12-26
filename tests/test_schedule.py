from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import engine, runner, timing
from haven.archive import Archive
from haven.population import new_world
from tests.test_society import WAIT, USAGE, message, say, step


class ScheduleTests(unittest.TestCase):
    def test_plan_then_sleep_until_original_deadline_across_restart(self):
        visit = WAIT | {"site": "hospital"}
        first = WAIT | {"after": 24, "plan": [visit]}
        with TemporaryDirectory() as temp, patch("haven.daily.build", return_value=({}, {})), \
                patch("haven.brains.decide", side_effect=[(first, USAGE), (WAIT, USAGE)]) as decide:
            path = Path(temp) / "run.db"
            with closing(Archive(path, create=True)) as archive:
                archive.initialize(new_world(1), {"seed": 1, "mode": "deepseek", "thinking": False})
                runner.execute(archive, 2)
            with closing(Archive(path)) as archive:
                runner.execute(archive, 2)
                _, noon, night, next_day = archive.history()
            self.assertEqual(noon["choices"]["R001"]["source"], "plan")
            self.assertEqual(noon["events"][0]["site"], "hospital")
            self.assertEqual((night["decisions"], night["events"][0]["ate"]), (0, True))
            self.assertEqual((next_day["day"], next_day["hour"]), (2, 6))
            self.assertEqual(decide.call_count, 2)
            self.assertEqual(decide.call_args.args[0]["wake"]["reason"], "timer")

    def test_other_alarms_do_not_run_a_step_and_own_deadline_cancels_remaining_steps(self):
        for delay in (2, 6):
            with self.subTest(delay=delay):
                world = new_world(2)
                step(world, R001={"plan": [WAIT], "after": delay}, R002={"after": 1})
                self.assertEqual(timing.due(world), ["R002"])
                step(world, R002={"after": 24})
                self.assertEqual((timing.hour(world), timing.due(world)), (6 + delay, ["R001"]))
                self.assertEqual(world["plans"], {})

    def test_failed_step_cancels_both_wait_and_plan(self):
        world = new_world(1)
        invalid = {"site": "H01", "action": {"type": "rest", "bed": "H01"}}
        step(world, R001={"after": 48, "plan": [invalid, WAIT]})
        engine.resolve(world, {"R001": invalid}, 1)
        self.assertEqual(world["plans"], {})
        self.assertEqual(world["alarms"]["R001"], {"at": 13, "reason": "failed"})

    def test_watched_public_speech_interrupts_but_private_and_own_messages_do_not(self):
        for reply in (False, True):
            with self.subTest(reply=reply):
                world = new_world(3)
                first = step(world, R001={"after": 48, "plan": [WAIT, WAIT], "watch_board": "North",
                                          "message": say("north")},
                             R002={"message": say("north", channel="direct", to="R003")})
                self.assertEqual(world["plans"]["R001"], [WAIT, WAIT])
                notice = say("NORTH")
                if reply:
                    board = next(e["id"] for e in first["events"] if e.get("channel") == "board")
                    notice = {"type": "respond", "ref": board, "stance": "support", "text": "NORTH"}
                ref = message(step(world, R002={"message": notice}))
                self.assertEqual(world["plans"], {})
                self.assertEqual(world["alarms"]["R001"], {"at": 13, "reason": "board", "ref": ref})
