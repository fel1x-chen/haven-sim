import json
import unittest
from unittest.mock import patch

from haven import brains, daily, timing
from haven.engine import observation, resolve
from haven.population import new_world
from tests.test_engine import waiting


WAIT = {"site": "square", "action": {"type": "wait"}}


class TimeTests(unittest.TestCase):
    def test_wake_only_when_due_and_deliver_a_message_early(self):
        world = new_world(3)
        resolve(world, {"R001": WAIT | {"after": 2}, "R002": WAIT | {"after": 48},
                        "R003": WAIT | {"plan": [WAIT]}}, 1)
        self.assertEqual((world["slot"], timing.hour(world), timing.due(world)), ("event", 8, ["R001"]))
        first = WAIT | {"message": {"type": "say", "channel": "direct", "to": "R002", "text": "hello"}}
        frame = resolve(world, {"R001": first}, 1)
        self.assertEqual([e["actor"] for e in frame["events"]], ["R001", "R001"])
        self.assertEqual((timing.hour(world), timing.due(world)), (9, ["R002"]))
        self.assertEqual(observation(world, "R002")["wake"]["reason"], "direct")
        resolve(world, {"R002": WAIT}, 1)
        self.assertEqual(world["slot"], "pm")
        self.assertEqual(world["plans"], {"R003": [WAIT]})

    def test_night_settlement_does_not_require_a_decision(self):
        world = new_world(1, provisioned=False)
        world["residents"]["R001"]["food"] = 1
        resolve(world, {"R001": WAIT | {"after": 72}}, 1)
        self.assertEqual(timing.due(world), [])
        self.assertEqual(resolve(world, {}, 1)["events"], [])
        night = resolve(world, {}, 1)
        self.assertEqual((night["decisions"], night["events"][0]["ate"]), (0, True))
        self.assertEqual((world["day"], world["slot"], timing.due(world)), (2, "am", ["R001"]))
        self.assertEqual(observation(world, "R001")["wake"]["reason"], "hunger")

    def test_a_local_reply_does_not_wake_an_absent_author(self):
        world = new_world(3)
        board = {"type": "say", "channel": "board", "text": "hello"}
        frame = resolve(world, {"R001": WAIT | {"message": board, "after": 48}, "R002": WAIT, "R003": WAIT}, 1)
        reply = board | {"channel": "local", "reply_to": frame["events"][-1]["id"]}
        resolve(world, {"R002": WAIT | {"site": "north", "message": reply}, "R003": WAIT}, 1)
        self.assertEqual(world["slot"], "night")
        self.assertNotIn("R001", timing.due(world))
        self.assertEqual(observation(world, "R001")["contacts"], {})

    def test_repair_site_and_reject_invalid_alarms(self):
        view = observation(new_world(1), "R001")
        valid = WAIT | {"intent": "check", "site": "A"}
        usage = {"prompt_tokens": 10, "completion_tokens": 1}
        with patch("haven.brains.request_json", side_effect=[(valid | {"site": "farms"}, usage), (valid, usage)]):
            self.assertEqual(brains.decide(view)[0], valid)
        brains._validate(valid | {"after": 24, "plan": [WAIT], "watch_board": "North"})
        for fields in ({"after": 0}, {"after": True}, {"after": 169}, {"watch": "Lab"},
                       {"watch_board": "x"}, {"watch_board": " ", "after": 24},
                       {"plan": [WAIT | {"reflection": {"note": "x"}}]}):
            with self.subTest(fields=fields), self.assertRaises(brains.DecisionError):
                brains._validate(valid | fields)


class MemoryTests(unittest.TestCase):
    def test_private_opinion_has_a_source_and_survives_recent_memory(self):
        w = new_world(3)
        w["demography"] = "fixed"
        first = waiting(w)
        first["R001"]["message"] = {"type": "say", "channel": "direct", "to": "R002", "text": "secret"}
        am = resolve(w, first, 2)
        ref = am["events"][-1]["id"]
        second = waiting(w)
        note = {"note": "my view", "ref": ref, "about": "R001", "trust": -1,
                "goal": "new goal", "outlook": "cautious"}
        second["R002"]["reflection"] = note
        second["R003"]["reflection"] = note
        pm = resolve(w, second, 2)
        person = observation(w, "R002")
        self.assertEqual((person["self"]["goal"], person["self"]["outlook"]), ("new goal", "cautious"))
        self.assertEqual(person["contacts"]["R001"]["trust"], -1)
        self.assertEqual(observation(w, "R001")["contacts"]["R002"]["trust"], 0)
        outsider = observation(w, "R003")
        self.assertNotIn("secret", json.dumps(outsider))
        self.assertEqual((outsider["contacts"], outsider["journal"]), ({}, []))
        self.assertIn("unknown_memory", [e.get("reason") for e in pm["events"]])
        night = resolve(w, second, 2)
        self.assertIn("already_reflected", [e.get("reason") for e in night["events"]])
        self.assertNotIn("my view", json.dumps(daily.build([am, pm, night], use_model=False)))
        self.assertNotIn("my view", json.dumps(observation(w, "R001")))
        for i in range(12):
            intents = waiting(w)
            intents["R002"]["reflection"] = {"note": f"other thought {i}"}
            resolve(w, intents, 2)
        person = observation(w, "R002")
        self.assertNotIn(ref, [e["id"] for e in person["memory"]])
        self.assertEqual(person["journal"][0]["note"], "my view")
        self.assertEqual(person["contacts"]["R001"]["trust"], -1)

    def test_deliveries_record_direction_without_prescribing_trust(self):
        w = new_world(2)
        intents = waiting(w)
        intents["R001"]["action"] = {"type": "give", "item": "food", "qty": 2, "to": "R002"}
        intents["R002"]["receive_from"] = ["R001"]
        resolve(w, intents, 1)
        a = observation(w, "R001")["contacts"]["R002"]
        b = observation(w, "R002")["contacts"]["R001"]
        self.assertEqual((a["given"], b["received"], a["received"], b["given"]), (2, 2, 0, 0))
        self.assertEqual((a["trust"], b["trust"]), (0, 0))
