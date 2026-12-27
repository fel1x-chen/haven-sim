import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from haven.brains import DecisionError, InvalidJSON, decide, review
from haven.engine import observation, resolve
from haven.population import new_world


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
        data = json.loads(body["messages"][1]["content"])
        self.assertIn("use 和 rest 不可用", data.pop("now"))
        self.assertEqual(data, self.view)
        self.assertEqual(body["thinking"]["type"], "disabled")
        self.assertEqual(body["response_format"]["type"], "json_object")
        decide(self.view, thinking=True)
        self.assertEqual(json.loads(self.send.call_args.args[0].data)["thinking"]["type"], "enabled")

    def test_history_labels_are_not_executable_actions(self):
        self.respond(self.idea | {"action": {"type": "harvest"}})
        with self.assertRaisesRegex(DecisionError, "action.type"):
            decide(self.view | {"memory": [{"action": "harvest", "actor": "R003", "id": "E1",
                                            "kind": "action", "day": 1, "hour": 6, "origin": "personal"}]})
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

    def test_bad_json_inside_a_valid_envelope_is_corrected_once_and_charged(self):
        first = InvalidJSON('{"intent":', self.usage)
        with patch("haven.brains.request_json", side_effect=[first, (self.idea, self.usage)]) as ask:
            choice, usage = decide(self.view)
        self.assertEqual(usage["calls"], 2)
        self.assertEqual(usage["prompt_tokens"], 2*self.usage["prompt_tokens"])
        self.assertEqual(choice, self.idea)
        self.assertEqual(ask.call_args.args[1]["correction"]["previous"], first.content)

    def test_evidence_labels_cannot_be_supplied_by_the_resident(self):
        self.respond({"type": "json_object", "site": "square", "action": {"type": "wait"},
                      "reflection": {"note": "heard", "ref": "E3", "basis": "personal"}})
        choice, _ = decide(self.view)
        self.assertNotIn("type", choice)
        self.assertNotIn("basis", choice["reflection"])

    def test_imminent_risk_is_personal_and_does_not_replace_the_decision(self):
        w = new_world(2, provisioned=False)
        w["slot"] = "night"
        w["population_rules"]["hunger_limit"] = 3
        w["residents"]["R001"].update(food=0, days_hungry=2)
        self.assertNotIn("outcome", observation(w, "R002"))
        view = observation(w, "R001")
        self.assertEqual(view["outcome"]["hunger_limit"], 3)
        self.respond(self.idea)
        self.assertEqual(decide(view)[0]["action"], {"type": "wait"})
        messages = json.loads(self.send.call_args.args[0].data)["messages"]
        self.assertIn("不会有明天", json.loads(messages[1]["content"])["now"])
        w["demography"] = "fixed"
        self.assertNotIn("hunger_limit", observation(w, "R001")["outcome"])

    def test_personal_aims_actions_and_review_use_the_same_living_conditions(self):
        world = new_world(1)
        world["residents"]["R001"]["food"] = 0
        view = observation(world, "R001")
        self.respond({"interest": "quiet", "tradeoff": "attention", "days": 2})
        aim, _ = review(view)
        self.assertNotIn("goal", aim)
        self.respond(self.idea)
        for slot in ("am", "pm", "night", "event"):
            self.assertEqual(decide(view | {"slot": slot})[0], self.idea)
        choice = self.idea | {"pursuit": aim, "action": {"type": "rest"}}
        failure = resolve(world, {"R001": choice}, 17)["events"][0]
        self.respond({"verdict": "keep", "ref": failure["id"], "assessment": "quiet", "days": 2})
        review(observation(world, "R001"))
        for call in self.send.call_args_list:
            instructions, payload = [m["content"] for m in json.loads(call.args[0].data)["messages"]]
            self.assertIn("免费基础餐", instructions)
            for stale in ("背包", "缺餐", "床位", "携带总重", "rest 仅 night"):
                self.assertNotIn(stale, instructions + payload)
        self.assertIn("退住", json.loads(payload)["last_failure"]["meaning"])
