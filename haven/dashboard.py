"""Local observer for a live Haven archive."""

from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3

from . import report, runner, timing
from .archive import _encode


def _people(world, metadata, pending):
    due = set(timing.due(world))
    people = {}
    for rid, p in world["residents"].items():
        intent = pending.get(rid)
        if not p["alive"]:
            status = "dead"
        elif p["age"] < world["population_rules"]["adult_age"]:
            status = "minor"
        elif intent is not None:
            status = "reviewed" if "_review" in intent else "decided"
        else:
            status = "pending" if rid in due else "idle"
        model = runner.local_for(metadata, rid) or metadata
        person = {k: p[k] for k in ("name", "alive", "age", "site", "goal", "food", "energy")}
        person.update({k: p.get(k, {}) for k in ("temperament", "pursuit", "skills", "contacts")})
        person.update(model=model["model"], home=p.get("home"), status=status, recent=[], last_action=None)
        if status == "decided":
            action = intent["action"]
            kind = action["operation"] if action["type"] == "use" else action["type"]
            person["planned"] = {"site": intent["site"], "action": kind, "intent": intent.get("intent", "")}
        people[rid] = person
    return people


def _feed(db, people):
    events, daily = [], None
    for raw, in db.execute("SELECT frame FROM frames ORDER BY turn DESC LIMIT 32"):
        frame = json.loads(raw)
        day = frame["day"]
        hour = frame["hour"] if "hour" in frame else timing.hour(frame)
        if daily is None and "daily" in frame:
            daily = {"day": day, "headline": frame["daily"]["headline"]}
        for e in reversed(frame["events"]):
            if e["kind"] not in ("action", "say", "respond", "reflection", "birth", "death", "rejected"):
                continue
            event = e | {"day": day, "hour": hour}
            if len(events) < 70 and (e.get("action") != "wait" or e.get("intent") or e.get("need")):
                events.append(event)
            if e["kind"] not in ("action", "say", "respond"):
                continue
            person = people[e["actor"]]
            if e["kind"] == "action" and person["last_action"] is None:
                person["last_action"] = event
            recent = person["recent"]
            if len(recent) < 6:
                recent.append(event)
            elif not any(r["actor"] == e["actor"] for r in recent):
                recent[-1] = event
            if e.get("channel") == "direct":
                inbox = people[e["to"]]["recent"]
                if len(inbox) < 6:
                    inbox.append(event)
        if len(events) == 70 and daily and all(
                len(p["recent"]) == 6 and p["last_action"] for p in people.values()):
            break
    return events, daily


def snapshot(path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        turn, raw, metadata = db.execute("SELECT turn, world, metadata FROM state").fetchone()
        world = json.loads(raw)
        rows = db.execute("SELECT actor, intent FROM decisions WHERE turn = ?", (turn,))
        people = _people(world, json.loads(metadata), {rid: json.loads(intent) for rid, intent in rows})
        events, daily = _feed(db, people)
        return {"day": world["day"], "slot": world["slot"], "hour": timing.hour(world), "turn": turn - 1,
                "people": people, "events": events, "daily": daily}


def history(path: Path, after: int):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        metadata, = db.execute("SELECT metadata FROM state").fetchone()
        rows = db.execute("SELECT frame FROM frames WHERE turn > ? ORDER BY turn", (after,))
        frames = [json.loads(raw) for raw, in rows]
    return report._dataset(frames, json.loads(metadata)) if frames else [None, []]


def page():
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    replay = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    shared = replay.split("<!-- observer view -->")[1].split("<!-- standalone -->")[0]
    view, script = shared.split("<!-- observer logic -->")
    return template.replace("__REPLAY_VIEW__", view).replace("__REPLAY_SCRIPT__", script)


def server(path: Path, port: int):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            port = self.server.server_port
            hosts = self.headers.get_all("Host", [])
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed.update(("127.0.0.1", "localhost"))
            if len(hosts) != 1 or hosts[0] not in allowed:
                return self.send_error(403)
            if self.path == "/":
                data = page().encode("utf-8")
                content_type = "text/html"
            elif self.path == "/api/state":
                data = _encode(snapshot(path)).encode("utf-8")
                content_type = "application/json"
            elif self.path.partition("?")[0] == "/api/history":
                match = re.fullmatch(r"/api/history\?after=([0-9]{1,19})", self.path)
                if not match or int(match[1]) > 2**63 - 1:
                    return self.send_error(400)
                data = _encode(history(path, int(match[1]))).encode("utf-8")
                content_type = "application/json"
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(path: Path, port: int):
    snapshot(path)
    with server(path, port) as httpd:
        print(f"Haven · http://127.0.0.1:{httpd.server_port}/", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
