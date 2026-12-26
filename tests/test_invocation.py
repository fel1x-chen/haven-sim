from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from haven import extensions, rules
from haven.archive import Archive
from haven.engine import observation, resolve, stock
from haven.population import new_world


SPEC = {
    "name": "SkyLog", "description": "记录目击者",
    "operations": {
        "open": {"description": "发起", "from": "new", "to": "open", "by": "any",
                 "inputs": {}, "set": {"count": 0}, "guards": []},
        "sign": {"description": "签名", "from": "open", "to": "open", "by": "any",
                 "inputs": {}, "set": {"count": ["+", "$old.count", 1], "last": "$actor"}, "guards": []},
        "close": {"description": "封存", "from": "open", "to": "closed", "by": "owner",
                  "inputs": {}, "set": {}, "guards": []},
    },
}
WAIT = {"site": "square", "action": {"type": "wait"}}


def invoke(operation):
    return {"site": "square", "action": {"type": "invoke", "name": "SkyLog",
            "operation": operation, "args": {"id": "Orion"}}}


class InvocationTests(unittest.TestCase):
    def setUp(self):
        world = self.world = new_world(2)
        world["slot"] = "night"
        resolve(world, {"R001": WAIT | {"need": "private request"}, "R002": WAIT}, 7)
        self.ref, = world["projects"]
        rules.validate(SPEC)
        world["projects"][self.ref]["spec"] = SPEC
        extensions.transition(world, self.ref, "proposed", SPEC["description"])
        extensions.review(world, self.ref, "approved", "ok")
        self.assertNotIn("tools", observation(world, "R002"))
        extensions.publish(world)
        before = stock(world)
        frame = resolve(world, {"R001": invoke("open") | {"need": "private followup"}, "R002": WAIT}, 7)
        self.assertEqual([e["stage"] for e in frame["events"] if e["kind"] == "extension"],
                         ["proposed", "approved", "released"])
        self.assertEqual(before, frame["stock"])
        self.assertEqual(observation(world, "R002")["tools"]["SkyLog"]["records"]["Orion"]["count"], 0)
        self.stock = before

    def test_resume_and_single_writer_per_round(self):
        self.assertNotIn("private", str(observation(self.world, "R002")))
        self.assertIn("private followup", str(observation(self.world, "R001")))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "world.db"
            with closing(Archive(path, create=True)) as archive:
                archive.initialize(self.world, {"seed": 7})
            with closing(Archive(path)) as archive:
                world, meta = archive.load()
        frame = resolve(world, {"R002": invoke("sign"), "R001": invoke("sign")}, meta["seed"])
        actions = {e["actor"]: e for e in frame["events"] if e["kind"] == "action"}
        first, second = frame["order"]
        self.assertTrue(actions[first]["ok"])
        self.assertEqual(actions[second]["reason"], "record_busy")
        record = observation(world, second)["tools"]["SkyLog"]["records"]["Orion"]
        self.assertEqual((record["last"], record["count"]), (first, 1))
        self.assertEqual(frame["stock"], self.stock)

    def test_no_authority_and_disabled_writes_leave_public_record_intact(self):
        world = self.world
        frame = resolve(world, {"R001": WAIT, "R002": invoke("close")}, 7)
        action, = [e for e in frame["events"] if e.get("action") == "invoke"]
        self.assertEqual(action["reason"], "not_authorized")
        extensions.review(world, self.ref, "disabling", "暂停")
        resolve(world, {"R001": WAIT, "R002": WAIT}, 7)
        extensions.publish(world)
        self.assertNotIn("tools", observation(world, "R001"))
        frame = resolve(world, {"R001": invoke("close"), "R002": WAIT}, 7)
        action, = [e for e in frame["events"] if e.get("action") == "invoke"]
        self.assertEqual(action["reason"], "unknown_extension")
        self.assertEqual(world["projects"][self.ref]["records"]["Orion"]["state"], "open")
