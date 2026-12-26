from copy import deepcopy
import unittest

from haven.extensions import catalogue
from haven.rules import RuleError, apply, validate


def op(source, target, by, inputs, updates, *guards):
    return {
        "description": "公开记录", "from": source, "to": target, "by": by,
        "inputs": inputs, "set": updates, "guards": list(guards),
    }


INVITES = {
    "name": "Invites", "description": "双方确认邀约",
    "operations": {
        "offer": op("new", "open", "any", {"guest": "resident", "note": "text"},
                    {"invited": "$arg.guest", "note": "$arg.note", "place": "$site"},
                    ["$actor", "!=", "$arg.guest"]),
        "accept": op("open", "agreed", "invited", {}, {"signed": "$actor", "day": "$day"},
                     ["$site", "==", "$old.place"]),
        "cancel": op("open", "closed", "owner", {}, {}),
    },
}

QUOTAS = {
    "name": "Quota", "description": "记录每日可用名额",
    "operations": {
        "open": op("new", "open", "any", {"size": "int"}, {"left": "$arg.size", "used": 0}),
        "book": op("open", "open", "any", {"size": "int"},
                   {"used": ["+", "$old.used", "$arg.size"], "left": ["-", "$old.left", "$arg.size"],
                    "before": "$old.left"}, ["$arg.size", ">", 0]),
    },
}


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.records = {}
        self.active = {"R001", "R002", "R003"}
        validate(INVITES)
        validate(QUOTAS)

    def invoke(self, spec, operation, actor="R001", site="square", **args):
        return apply(spec, self.records, operation, {"id": "X", **args},
                     actor=actor, day=3, site=site, active=self.active)

    def test_signatures_and_ownership_use_engine_identity(self):
        original = self.invoke(INVITES, "offer", guest="R002", note="$old.owner")
        for actor, action, site, error in [
            ("R001", "accept", "square", "not_authorized"),
            ("R003", "cancel", "square", "not_authorized"),
            ("R002", "accept", "camp", "guard_failed"),
        ]:
            with self.assertRaisesRegex(RuleError, error):
                self.invoke(INVITES, action, actor, site)
            self.assertEqual(original, self.records)
        signed = self.invoke(INVITES, "accept", "R002")
        self.assertEqual(signed["X"], {"owner": "R001", "state": "agreed", "invited": "R002",
                                       "signed": "R002", "day": 3, "note": "$old.owner", "place": "square"})
        self.assertEqual(original["X"]["state"], "open")
        with self.assertRaisesRegex(RuleError, "wrong_state"):
            self.invoke(INVITES, "accept", "R002")
        with self.assertRaisesRegex(RuleError, "record_exists"):
            self.invoke(INVITES, "offer", guest="R002", note="again")

    def test_update_reads_old_values_and_commits_all_or_nothing(self):
        self.invoke(QUOTAS, "open", size=30)
        self.invoke(QUOTAS, "open", id="Y", size=40)
        changes = self.invoke(QUOTAS, "book", "R002", size=20)
        self.assertEqual(changes, {"X": {"owner": "R001", "state": "open", "used": 20,
                                         "left": 10, "before": 30}})
        self.assertEqual(list(self.records), ["Y", "X"])
        before = deepcopy(self.records)
        with self.assertRaisesRegex(RuleError, "integer_out_of_range"):
            self.invoke(QUOTAS, "book", "R003", size=15)
        self.assertEqual(before, self.records)
        self.assertEqual(self.records["Y"]["left"], 40)

    def test_bad_arguments_never_create_a_record(self):
        for size in (True, 1.5, -1, 1_000_001, "5", [], {}):
            with self.subTest(size=size), self.assertRaises(RuleError):
                self.invoke(QUOTAS, "open", size=size)
        for extra in ({"owner": "R002"}, {"id": "x" * 65}, {"actor": "deceased"}):
            with self.assertRaises(RuleError):
                self.invoke(QUOTAS, "open", size=3, **extra)
        with self.assertRaisesRegex(RuleError, "invalid_resident"):
            self.invoke(INVITES, "offer", guest="R004", note="hi")
        self.assertEqual(self.records, {})

    def test_validation_rejects_undeclared_reads_and_impersonation(self):
        for updates in (
            {"owner": "$actor"}, {"state": "closed"}, {"note": "$old.owner"},
            {"note": "$arg.unknown"}, {"note": "$world.stores"},
            {"invited": "$arg.note"}, {"invited": "R002"}, {"invited": "$site"},
            {"note": ["+", 1, ["-", 2, 3]]}, {"note": ["*", 1, 2]},
        ):
            candidate = deepcopy(INVITES)
            candidate["operations"]["offer"]["set"].update(updates)
            with self.subTest(updates=updates), self.assertRaises(RuleError):
                validate(candidate)
        for change in ({"code": "do_it()"}, {"guards": [[1, [], 2]]},
                       {"by": "nobody"}, {"inputs": {"id": "resident"}}):
            candidate = deepcopy(INVITES)
            candidate["operations"]["accept"].update(change)
            with self.subTest(change=change), self.assertRaises(RuleError):
                validate(candidate)

    def test_newer_posts_do_not_hide_a_personal_invitation(self):
        self.invoke(INVITES, "offer", guest="R002", note="first")
        for i in range(9):
            self.invoke(INVITES, "offer", id=str(i), guest="R003", note="other")
        project = {"spec": INVITES, "stage": "released", "records": self.records, "released_day": 1}
        world = {"projects": {"E1": project}}
        self.assertIn("X", catalogue(world, "R002")["Invites"]["records"])
