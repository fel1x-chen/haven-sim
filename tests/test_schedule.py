from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import brains, engine, mind, runner, timing
from haven.archive import Archive
from haven.population import new_world
from tests.test_society import WAIT, USAGE, message, say, step


class ScheduleTests(unittest.TestCase):
    def test_talking_while_waiting_is_not_a_loop_but_a_requested_review_still_wins(self):
        w = new_world(1)
        aim = {"day": 1, "hour": 6, "review_day": 5}
        step(w, R001={"pursuit": aim})
        step(w, R001={"message": say("What did you hear?")})
        step(w)
        view = engine.observation(w, "R001")
        self.assertIsNone(mind.review_reason(view))
        view["pursuit"]["rethink"] = True
        self.assertEqual(mind.review_reason(view), "requested")

    def test_voluntary_routine_repeats_the_operation_only_and_expires(self):
        first = {"site": "north", "action": {"type": "take", "container": "north", "qty": 1, "item": "food"},
                 "repeat": 1, "message": say("hello"), "receive_from": ["R002"]}
        w = new_world(1)
        w["residents"]["R001"]["pursuit"] = {"day": 1, "hour": 6, "review_day": 10}
        w["residents"]["R001"]["results"] = []
        with TemporaryDirectory() as temp, patch("haven.daily.build", return_value=({}, {})), \
                patch("haven.brains.decide", side_effect=[(first, USAGE)] + [(WAIT, USAGE)] * 5) as decide:
            path = Path(temp) / "routine.db"
            with closing(Archive(path, create=True)) as archive:
                archive.initialize(w, {"seed": 1, "mode": "deepseek", "thinking": False, "autonomy": True})
                runner.execute(archive, 1)
            with closing(Archive(path)) as archive:
                runner.execute(archive, 6)
                frames = archive.history()
                self.assertEqual(frames[3]["choices"]["R001"], {"source": "routine", "origin": "E1"})
                self.assertEqual([e.get("action") for e in frames[3]["events"]], ["take"])
                self.assertEqual(frames[3]["residents"]["R001"]["food"], 4)
                self.assertEqual(frames[6]["choices"]["R001"]["source"], "model")
                self.assertEqual(decide.call_count, 6)

    def test_message_failure_and_voluntary_cancellation_interrupt_the_routine(self):
        for fields, other in (({"repeat": 0}, {}), ({"site": "H01", "action": {"type": "rest"}}, {}),
                              ({}, {"message": say("hi", channel="direct", to="R001")})):
            w = new_world(2)
            step(w, R001={"repeat": 2})
            self.assertIn("am", engine.observation(w, "R001")["routines"])
            step(w, R001=fields, R002=other)
            self.assertNotIn("R001", w["routines"])

    def test_plan_shows_the_actual_upcoming_slots_after_a_midday_wake(self):
        w = new_world(1)
        step(w, R001={"after": 8})
        step(w)
        with patch("haven.brains.request_json", return_value=(WAIT, USAGE)) as ask:
            brains.decide(engine.observation(w, "R001"))
        self.assertIn("night(+6小时)、am(+16小时)、pm(+22小时)", ask.call_args.args[1]["now"])
        for invalid in (-1, 31, True):
            with self.assertRaises(brains.DecisionError):
                brains._validate(WAIT | {"repeat": invalid})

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
