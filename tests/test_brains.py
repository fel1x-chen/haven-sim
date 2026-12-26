import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from haven.brains import DecisionError, decide


class DecisionTests(unittest.TestCase):
    def setUp(self):
        env = patch("haven.brains.os")
        env.start().environ = {"DEEPSEEK_API_KEY": "mock-value"}
        self.addCleanup(env.stop)
        http = patch("haven.brains.urlopen")
        self.send = http.start()
        self.addCleanup(http.stop)
        self.view = {"self": {"id": "R003", "name": "Noah Cole"}, "slot": "pm", "day": 1}
        self.idea = {"intent": "与人交谈", "action": {"type": "wait"}, "site": "square"}
        self.usage = {"prompt_tokens": 821, "completion_tokens": 120}

    def respond(self, idea, reason="stop"):
        result = {
            "choices": [{"finish_reason": reason, "message": {"content": json.dumps(idea)}}],
            "usage": self.usage,
        }
        self.send.return_value.__enter__.return_value.read.return_value = json.dumps(result).encode()

    def test_personal_view_and_plan(self):
        idea = dict(
            self.idea,
            message={"type": "say", "channel": "direct", "to": "R002", "text": "明天见。"},
            plan=[{"site": "H02", "action": {"type": "rest", "bed": "H02"}}],
            need="希望能当面出示可转交的票据。",
        )
        self.respond(idea)
        self.assertEqual(decide(self.view), (idea, self.usage))
        request = self.send.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer mock-value")
        body = json.loads(request.data)
        self.assertEqual(json.loads(body["messages"][1]["content"]), self.view)
        self.assertEqual(body["thinking"]["type"], "disabled")
        self.assertEqual(body["response_format"]["type"], "json_object")
        decide(self.view, thinking=True)
        self.assertEqual(json.loads(self.send.call_args.args[0].data)["thinking"]["type"], "enabled")

    def test_history_labels_are_not_executable_actions(self):
        self.respond(self.idea | {"action": {"type": "harvest"}})
        with self.assertRaisesRegex(DecisionError, "action.type"):
            decide(self.view | {"memory": [{"action": "harvest"}]})
        self.assertEqual(self.send.call_count, 2)
        payload = json.loads(json.loads(self.send.call_args.args[0].data)["messages"][1]["content"])
        self.assertIn("action.type", payload["correction"]["error"])
        action = {"type": "use", "device": "A", "operation": "harvest"}
        intent = self.idea | {"plan": [{"site": "A", "action": action}]}
        self.respond(intent)
        self.assertEqual(decide(self.view), (intent, self.usage))

    def test_invalid_output_cannot_become_an_action(self):
        invalid = [
            {"actor": "R002"},
            {"action": {"type": "create_money"}},
            {"action": {"type": "give", "to": "R002", "item": "food", "qty": True}},
            {"message": {"type": "say", "channel": "direct", "text": "你好"}},
            {"plan": [self.idea] * 7},
            {"plan": [dict(self.idea, plan=[])]},
        ]
        for fields in invalid:
            with self.subTest(fields=fields):
                self.respond(self.idea | fields)
                with self.assertRaises(DecisionError):
                    decide(self.view)
        self.respond(self.idea, reason="length")
        with self.assertRaisesRegex(DecisionError, "finish_reason"):
            decide(self.view)

    def test_corrected_decision_counts_both_responses(self):
        malformed = self.idea | {"need": {"tool": "unstructured"}}
        fixed = self.idea | {"need": "工具需求"}
        with patch("haven.brains.request_json", side_effect=[(malformed, self.usage), (fixed, self.usage)]):
            intent, usage = decide(self.view)
        self.assertEqual(intent, fixed)
        self.assertEqual(usage, {"calls": 2, "prompt_tokens": 1642, "completion_tokens": 240})

    def test_errors_do_not_include_credentials_or_body(self):
        self.send.return_value.__enter__.return_value.read.return_value = b"mock-value"
        with self.assertRaisesRegex(DecisionError, "^Malformed DeepSeek JSON response$"):
            decide(self.view)
        self.send.side_effect = HTTPError("url", 401, "mock-value", {}, None)
        with self.assertRaisesRegex(DecisionError, "^DeepSeek HTTP 401$"):
            decide(self.view)
