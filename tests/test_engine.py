import json
import unittest

from haven.engine import observation, resolve
from haven.population import active_ids, new_world


def waiting(world, site="square"):
    return {rid: {"site": site, "action": {"type": "wait"}} for rid in active_ids(world)}


def memory_text(world, rid):
    return json.dumps(observation(world, rid)["memory"], ensure_ascii=False)


class EngineTests(unittest.TestCase):
    def test_unsubmitted_or_forged_actor_stops_round_without_mutations(self):
        w = new_world(2)
        before = json.dumps(w)
        intents = waiting(w)
        intents["R003"] = intents.pop("R001")
        with self.assertRaises(ValueError):
            resolve(w, intents, 7)
        self.assertEqual(before, json.dumps(w))

    def test_deterministic_draw_and_resume_without_mutating_history(self):
        w = new_world(3)
        actions = waiting(w)
        actions["R001"]["message"] = {"type": "say", "channel": "board", "text": "P17"}
        first = resolve(w, actions, 7)
        snapshot = json.dumps(first)
        self.assertNotIn("memory", first["residents"]["R001"])
        clone = json.loads(json.dumps(w))
        days = [first]
        for _ in range(8):
            actions = waiting(w)
            if w["slot"] == "night":
                actions = {rid: {"site": "H01", "action": {"type": "rest", "bed": "H01"}}
                           for rid in actions}
            frame = resolve(w, actions, 7)
            self.assertEqual(frame, resolve(clone, dict(reversed(actions.items())), 7))
            days.append(frame)
        self.assertEqual(w, clone)
        self.assertEqual((w["day"], w["slot"]), (4, "am"))
        self.assertEqual(days[-1]["stock"], 90)
        self.assertEqual(snapshot, json.dumps(first))
        ids = [e["id"] for frame in days for e in frame["events"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual(len(observation(w, "R001")["memory"]), 12)

    def test_private_messages_reject_guessing_and_widening_a_thread(self):
        w = new_world(3)
        decisions = waiting(w)
        decisions["R001"]["message"] = {
            "type": "say", "channel": "direct", "to": "R002", "text": "private P17",
            "suggested": [{"site": "north", "action": {"type": "take"}}],
        }
        message = resolve(w, decisions, 7)["events"][-1]
        ref = message["id"]
        self.assertIn("private P17", memory_text(w, "R002"))
        self.assertNotIn("private P17", memory_text(w, "R003"))
        self.assertEqual(w["residents"]["R002"]["site"], "square")

        decisions = waiting(w)
        decisions["R002"]["message"] = {
            "type": "say", "channel": "board", "text": "broadcast reply", "reply_to": ref}
        decisions["R003"]["message"] = {"type": "respond", "ref": ref, "stance": "support"}
        messages = resolve(w, decisions, 7)["events"][3:]
        self.assertEqual({m["reason"] for m in messages}, {"wider_audience", "unavailable_message"})
        self.assertNotIn(ref, w["stances"])
        self.assertNotIn("broadcast reply", memory_text(w, "R003"))

        for stance in ("support", "oppose", "withdraw"):
            decisions = waiting(w)
            decisions["R002"]["message"] = {"type": "respond", "ref": ref, "stance": stance}
            resolve(w, decisions, 7)
            self.assertEqual(w["stances"][ref], {} if stance == "withdraw" else {"R002": stance})
            self.assertNotIn('"kind": "respond"', memory_text(w, "R003"))

    def test_local_witnesses_see_work_but_not_private_motives(self):
        w = new_world(3)
        actions = waiting(w, "station")
        actions["R003"]["site"] = "north"
        actions["R001"].update(
            intent="hidden motive", need="private idea",
            action={"type": "use", "device": "switch", "operation": "route", "args": {"lines": ["A"]}},
            message={"type": "say", "channel": "local", "text": "local news"},
        )
        resolve(w, actions, 7)
        self.assertIn("hidden motive", memory_text(w, "R001"))
        witness = memory_text(w, "R002")
        self.assertIn("local news", witness)
        self.assertIn("route", witness)
        self.assertNotIn("hidden motive", witness)
        self.assertNotIn("private idea", witness)
        remote = observation(w, "R003")
        self.assertEqual(remote["nearby"], {})
        self.assertEqual(remote["lines"], ["A"])
        self.assertEqual(remote["stores"], {"north": w["stores"]["north"]})
        self.assertNotIn("R001", memory_text(w, "R003"))

    def test_birth_death_and_care_conserve_food(self):
        w = new_world(3, provisioned=False)
        w["demography"] = "fixed"
        w["slot"] = "night"
        w["births"] = [{"day": 1, "parents": ["R001", "R002"]}]
        w["deaths"] = {"R003": 1}
        decisions = waiting(w)
        decisions["R001"]["co_parent"] = "R002"
        first = resolve(w, decisions, 7)
        self.assertEqual(first["stock"], 87)
        self.assertEqual(first["population"], 3)
        self.assertFalse(first["residents"]["R003"]["alive"])
        self.assertEqual(first["residents"]["R004"]["age"], 0)
        self.assertIsNone(w["residents"]["R002"]["co_parent"])
        for _ in range(3):
            frame = resolve(w, waiting(w), 7)
        self.assertEqual(frame["stock"], 84)
        self.assertEqual(set(frame["order"]), {"R001", "R002"})
        self.assertEqual(w["stores"]["estate:R003"], 2)
