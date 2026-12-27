from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from haven import dashboard
from haven.__main__ import main
from haven.archive import Archive
from haven.population import new_world
from tests.test_society import WAIT, say, step


class DashboardTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "岛 #1.db"
        self.archive = self.enterContext(closing(Archive(self.path, create=True)))
        self.meta = {"mode": "mixed", "model": "cloud", "local_groups": [
            {"model": "small", "port": 12341, "residents": ["R001"]},
            {"model": "large", "port": 12342, "residents": ["R002"]},
        ]}

    def test_pending_reviews_and_choices_never_return_private_inputs(self):
        w = new_world(6)
        w["alarms"] = {"R004": {"at": 12}}
        w["residents"]["R005"]["age"] = 9
        w["residents"]["R006"]["alive"] = False
        self.archive.initialize(w, self.meta)
        self.archive.record("R001", {"_review": {"goal": "private"}}, {})
        self.archive.record("R002", WAIT | {"_input": {"prompt": "private"}}, {})
        snapshot = dashboard.snapshot(self.path)
        self.assertEqual((snapshot["turn"], snapshot["daily"], snapshot["events"]), (0, None, []))
        people = snapshot["people"]
        self.assertEqual([p["status"] for p in people.values()],
                         ["reviewed", "decided", "pending", "idle", "minor", "dead"])
        self.assertEqual([p["model"] for p in people.values()][:3], ["small", "large", "cloud"])
        self.assertNotIn("planned", people["R001"])
        self.assertEqual(people["R002"]["planned"], {"site": "square", "action": "wait", "intent": ""})
        self.assertNotIn("private", json.dumps(snapshot))
        self.assertNotIn("port", json.dumps(snapshot))

    def test_concurrent_settlement_appears_only_in_the_next_snapshot(self):
        w = new_world(2)
        self.archive.initialize(w, self.meta)
        frame = step(w, R001={"message": say("Hi", channel="direct", to="R002")})
        frame["daily"] = {"headline": "News", "warning": "private"}
        frame["choices"] = {"R001": {"raw": "private"}}
        feed = dashboard._feed

        def finish_then_read(db, people):
            self.archive.finish(w, frame)
            return feed(db, people)

        with patch.object(dashboard, "_feed", finish_then_read):
            self.assertEqual(dashboard.snapshot(self.path)["events"], [])
        data = dashboard.snapshot(self.path)
        self.assertEqual((data["turn"], data["slot"], data["hour"]), (1, "pm", 12))
        self.assertEqual(data["daily"], {"day": 1, "headline": "News"})
        self.assertNotIn("private", json.dumps(data))
        message, = data["events"]
        self.assertEqual((message["text"], message["day"], message["hour"]), ("Hi", 1, 6))
        for person in data["people"].values():
            self.assertEqual(person["recent"], [message, person["last_action"]])

    def _client(self):
        httpd = self.enterContext(dashboard.server(self.path, 0))
        worker = Thread(target=httpd.serve_forever, args=(0.01,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(httpd.shutdown)
        self.assertEqual(httpd.server_address[0], "127.0.0.1")
        return self.enterContext(closing(HTTPConnection(*httpd.server_address, timeout=3)))

    def test_http_history_includes_only_new_settled_rounds(self):
        w = new_world(2)
        self.archive.initialize(w, self.meta | {"seed": 1, "population": 2})
        client = self._client()

        def get(after):
            client.request("GET", f"/api/history?after={after}")
            res = client.getresponse()
            body = res.read()
            return json.loads(body) if res.status == 200 else res.status

        self.assertEqual(get(0), [None, []])
        self.archive.finish(w, step(w))
        self.archive.finish(w, step(w))
        self.archive.record("R001", WAIT | {"intent": "pending draft"}, {})
        meta, frames = get(0)
        self.assertEqual([f["slot"] for f in frames], ["am", "pm"])
        self.assertNotIn("port", meta["local_groups"][0])
        self.assertNotIn("pending draft", json.dumps(frames))
        self.assertEqual(get(1), [meta, frames[1:]])
        self.assertEqual(get(2), [None, []])
        for invalid in ("-1", "1.5", "0&after=1", 2**63):
            self.assertEqual(get(invalid), 400)

    def test_http_reads_live_changes_and_rejects_remote_hosts_and_writes(self):
        self.archive.initialize(new_world(2), self.meta)
        client = self._client()

        def get(method="GET", **headers):
            client.request(method, "/api/state", headers=headers)
            res = client.getresponse()
            body = res.read()
            self.assertIsNone(res.getheader("Access-Control-Allow-Origin"))
            if res.status == 200:
                self.assertEqual(res.getheader("Cache-Control"), "no-store")
                return json.loads(body)["people"]["R001"]["status"]
            return res.status

        self.assertEqual(get(), "pending")
        self.archive.record("R001", WAIT, {})
        version = self.archive.db.execute("PRAGMA data_version").fetchone()
        self.assertEqual(get(), "decided")
        self.assertEqual(get(Host="outside.test"), 403)
        self.assertEqual(get("POST"), 501)
        self.assertEqual(version, self.archive.db.execute("PRAGMA data_version").fetchone())
        self.assertEqual(self.archive.pending(), {"R001": WAIT})

    def test_cli_opens_no_writable_archive_and_needs_no_key(self):
        with patch("haven.__main__.os") as system, patch.object(dashboard, "serve") as serve:
            main(["dashboard", "--db", str(self.path)])
            serve.assert_called_once_with(self.path, 8765)
            system.environ.get.assert_not_called()
