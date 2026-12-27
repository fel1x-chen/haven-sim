from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from haven import brains
from haven.__main__ import main
from haven.archive import Archive
from haven.engine import observation
from haven.population import new_world
from haven.verify import verify


def reply(answer, tokens=20):
    return json.dumps({
        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
        "usage": {"prompt_tokens": tokens, "completion_tokens": 10},
    }).encode()


ORIGIN = {"interest": "quiet", "tradeoff": "time", "goal": "wander", "test": "walk alone", "days": 3}
WAIT = {"site": "square", "action": {"type": "wait"}, "intent": "look around"}


class ModelRouting(unittest.TestCase):
    def setUp(self):
        self.db = Path(self.enterContext(TemporaryDirectory())) / "world.db"
        self.cli = ["--db", str(self.db), "--rounds", "1"]
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.http = self.enterContext(patch("haven.brains.HTTPConnection"))
        self.local = self.http.return_value.getresponse.return_value
        self.local.status = 200
        self.cloud = self.enterContext(patch("haven.brains.urlopen"))
        self.enterContext(patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}))

    def test_local_only_uses_loopback_including_correction_and_daily(self):
        self.local.read.side_effect = [reply(x) for x in (ORIGIN, {}, WAIT, WAIT, WAIT)]
        main(["run", "--db", str(self.db), "--population", "1", "--local-model", "small", "--local-port", "8123"])
        self.cloud.assert_not_called()
        self.http.assert_called_with("127.0.0.1", 8123, timeout=180)
        for call in self.http.return_value.request.call_args_list:
            method, path, body, headers = call.args
            self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
            request = json.loads(body)
            self.assertEqual(request["model"], "small")
            self.assertEqual(request["response_format"]["type"], "json_schema")
            self.assertNotIn("thinking", request)
            self.assertNotIn("Authorization", headers)
        with closing(Archive(self.db)) as archive:
            self.assertEqual(archive.usage()["calls"], 5)
            self.assertIn("daily", archive.history()[-1])
            self.assertEqual(archive.load()[1]["mode"], "local")
        self.assertEqual(verify(self.db), (3, False))

    def test_mixed_keeps_assignments_and_accounts_separately_on_resume(self):
        os.environ["DEEPSEEK_API_KEY"] = "test"
        self.local.read.side_effect = [reply(x) for x in (ORIGIN, WAIT, WAIT)]
        remote = self.cloud.return_value.__enter__.return_value
        remote.read.side_effect = [reply(x, 40) for x in (ORIGIN, WAIT, WAIT)]
        main(["run", *self.cli, "--population", "2", "--local-model", "small", "--local-count", "1"])
        main(["resume", *self.cli])
        with closing(Archive(self.db)) as archive:
            _, meta = archive.load()
            self.assertEqual((meta["mode"], meta["extensions"]), ("mixed", "off"))
            local_id, = meta["local"]["residents"]
            self.assertEqual([f["choices"][local_id]["usage"]["prompt_tokens"] for f in archive.history()], [40, 20])
        self.assertIn("本地 居民 3 次调用　输入 60 tokens", self.out.getvalue())
        self.assertIn("DeepSeek 居民 3 次调用　输入 120 tokens", self.out.getvalue())
        self.assertEqual(self.cloud.call_count, 3)
        self.assertEqual(self.http.call_count, 3)
        main(["residents", "--db", str(self.db)])
        self.assertIn("本地 · small", self.out.getvalue())

    def test_local_speech_is_optional_and_direct_messages_have_a_recipient(self):
        world = new_world(2)
        message = {"type": "say", "channel": "direct", "to": "R002", "text": "Later?"}
        self.local.read.return_value = reply(WAIT | {"message": message})
        decision, _ = brains.decide(observation(world, "R001"), local={"model": "small", "port": 8123})
        self.assertEqual(decision["message"], message)
        request = json.loads(self.http.return_value.request.call_args.args[2])
        schema = request["response_format"]["json_schema"]["schema"]
        self.assertNotIn("message", schema["required"])
        variants = schema["properties"]["message"]["anyOf"]
        direct, = [m for m in variants if m["properties"].get("channel") == {"const": "direct"}]
        self.assertIn("to", direct["required"])
        self.assertIn("reply_to", direct["properties"])
        self.assertIn("免费基础餐", request["messages"][0]["content"])

    def test_local_failure_does_not_redirect_or_spend_a_cloud_request(self):
        os.environ["DEEPSEEK_API_KEY"] = "test"
        self.local.status = 307
        with self.assertRaisesRegex(brains.DecisionError, "Local model HTTP 307"):
            brains.request_json("test", {}, local={"model": "small", "port": 8080})
        self.cloud.assert_not_called()
        self.http.return_value.close.assert_called_once()
