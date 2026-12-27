from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from haven import brains, daily
from haven.engine import resolve
from haven.population import new_world


USAGE = {"prompt_tokens": 350, "completion_tokens": 126}


def day(*, provisioned=True):
    world = new_world(2, provisioned=provisioned)
    world["demography"] = "fixed"
    wait = {"site": "square", "action": {"type": "wait"}}
    board = {"type": "say", "channel": "board", "text": "周日有空一起观星吗？"}
    private = {"type": "say", "channel": "direct", "to": "R001", "text": "secret direct"}
    am = resolve(world, {"R001": wait | {"message": board},
                         "R002": wait | {"message": private, "intent": "secret purpose", "need": "secret need"}}, 7)
    post, = [e for e in am["events"] if e.get("channel") == "board"]
    direct, = [e for e in am["events"] if e.get("channel") == "direct"]
    reply = {"type": "respond", "stance": "support"}
    pm = resolve(world, {
        "R001": wait | {"message": reply | {"ref": direct["id"], "text": "secret reply"}},
        "R002": wait | {"message": reply | {"ref": post["id"], "text": "我有空"}},
    }, 7)
    local = {"type": "say", "channel": "local", "text": "secret local"}
    night = resolve(world, {"R001": wait | {"message": local}, "R002": wait}, 7)
    return [am, pm, night], post["id"], direct["id"]


@patch("haven.brains.request_json")
class DailyTests(unittest.TestCase):
    def test_only_public_sources_reach_editor(self, request):
        frames, ref, private = day()
        frames[0]["events"].extend([
            {"id": "E81", "kind": "extension", "stage": "approved", "name": "secret draft"},
            {"id": "E82", "kind": "extension", "stage": "released", "name": "SkyLog",
             "text": "公开观测记录", "ref": "secret need"},
            {"id": "E83", "kind": "extension", "stage": "disabled", "name": "OldLog", "text": "secret reason"},
            {"id": "E84", "kind": "action", "actor": "R001", "action": "invoke", "ok": True,
             "intent": "secret intent", "need": "secret followup",
             "details": {"name": "SkyLog", "operation": "sign", "args": {"id": "Orion"},
                         "changes": {"Orion": {"state": "open", "topic": "猎户座观测"}}}},
        ])
        original = deepcopy(frames)
        request.return_value = ({"groups": [["E82", "E84"], [ref]]}, USAGE)
        edition, usage = daily.build(frames, use_model=True)
        request.assert_called_once()
        payload = json.dumps(request.call_args.args[1], ensure_ascii=False)
        for text in ("Grace Miller", "我有空", "SkyLog", "OldLog", "Orion", "猎户座观测"):
            self.assertIn(text, payload)
        self.assertNotIn("secret", payload)
        self.assertNotIn(f'"{private}"', payload)
        self.assertEqual(usage, USAGE)
        self.assertNotIn("warning", edition)
        self.assertEqual(edition["headline"], "SkyLog 已发布")
        entry, speech = edition["stories"]
        self.assertEqual(entry["refs"], ["E82", "E84"])
        self.assertIn("猎户座观测", entry["body"])
        self.assertNotIn("topic=", entry["body"])
        self.assertEqual(speech["refs"], [ref])
        self.assertIn("Grace Miller", speech["body"])
        self.assertIn("“周日有空一起观星吗？”", speech["body"])
        self.assertIn("公告板新增 2 条", edition["summary"])
        self.assertNotIn("缺餐", edition["summary"])
        self.assertEqual(frames, original)

    def test_unverified_editor_copy_is_replaced_without_losing_token_usage(self, request):
        frames, ref, private = day()
        baseline, _ = daily.build(frames, use_model=False)
        self.assertNotIn("secret", daily.markdown(1, baseline))
        for answer in ({"groups": [[private]]}, {"groups": [["E999"]]}, {"groups": [[]]},
                       {"groups": [[{}]]}, {"groups": [[ref], [ref]]},
                       {"groups": [[ref]], "headline": "三人回应"}):
            request.return_value = (answer, USAGE)
            edition, usage = daily.build(frames, use_model=True)
            self.assertTrue(edition.pop("warning"))
            self.assertEqual(edition, baseline)
            self.assertEqual(usage, USAGE)
        request.side_effect = brains.DecisionError("secret error")
        edition, usage = daily.build(frames, use_model=True)
        self.assertNotIn("secret", edition.pop("warning"))
        self.assertEqual((edition, usage), (baseline, {}))

    def test_public_response_to_yesterday_publishes_only_todays_evidence(self, request):
        world = new_world(2)
        world["slot"] = "night"
        wait = {"site": "square", "action": {"type": "wait"}}
        board = {"type": "say", "channel": "board", "text": "昨日公告"}
        yesterday = resolve(world, {"R001": wait | {"message": board}, "R002": wait}, 7)
        post, = [e for e in yesterday["events"] if e.get("channel") == "board"]
        reply = {"type": "respond", "ref": post["id"], "stance": "oppose", "text": "我有不同意见。"}
        morning = resolve(world, {"R001": wait, "R002": wait | {"message": reply}}, 7)
        response, = [e for e in morning["events"] if e["kind"] == "respond"]
        frames = [morning] + [resolve(world, {"R001": wait, "R002": wait}, 7) for _ in range(2)]
        request.return_value = ({"groups": [[response["id"]]]}, USAGE)
        edition, _ = daily.build(frames, use_model=True)
        story, = edition["stories"]
        self.assertNotIn("warning", edition)
        self.assertIn("Ethan Brooks", story["body"])
        self.assertIn("表示反对", story["body"])
        self.assertIn("我有不同意见。", story["body"])
        self.assertNotIn("昨日公告", story["body"])
        self.assertEqual(story["refs"], [response["id"]])

    def test_partial_quiet_day_needs_no_editor(self, request):
        frames, _, _ = day(provisioned=False)
        edition, usage = daily.build(frames[-1:], use_model=True)
        self.assertEqual((edition["stories"], usage), ([], {}))
        self.assertIn("结余 58 份", edition["summary"])
        self.assertIn("消耗 2 份", edition["summary"])
        request.assert_not_called()

    def test_offline_reports_real_harvest_missed_meal_and_death(self, request):
        w = new_world(2, provisioned=False)
        w["residents"]["R002"]["food"] = 0
        w["deaths"] = {"R002": 1}
        wait = {"site": "square", "action": {"type": "wait"}}
        worker = {"site": "A", "action": {"type": "use", "device": "A", "operation": "harvest"}}
        frames = [resolve(w, {"R001": a, "R002": wait}, 7) for a in (worker, wait, wait)]
        edition, _ = daily.build(frames, use_model=False)
        text = daily.markdown(1, edition)
        for value in ("世界日报", "第 1 天", "日终人口 1 人", "缺餐 1 人", "收获 4 份", "结余 60 份", "Ethan Brooks"):
            self.assertIn(value, text)
        request.assert_not_called()

    def test_public_record_grant_uses_settled_permissions_only(self, request):
        world = new_world(2)
        wait = {"site": "square", "action": {"type": "wait"}}
        create = {"type": "record", "operation": "create", "name": "Sky", "text": "已移交管理权"}
        grant = {"type": "record", "operation": "grant", "id": "C1", "resident": "R002", "right": "write"}
        frames = [resolve(world, {"R001": wait | {"action": a}, "R002": wait}, 7) for a in (create, grant, grant)]
        edition, _ = daily.build(frames, use_model=False)
        self.assertIn("写入公共记录 1 次", edition["summary"])
        story, = edition["stories"]
        self.assertIn("Grace Miller 授予 Ethan Brooks 编辑权", story["body"])
        event, = [e for e in frames[1]["events"] if e.get("action") == "record"]
        self.assertEqual(story["refs"], [event["id"]])
        self.assertNotIn("已移交管理权", daily.markdown(1, edition))
        request.assert_not_called()
