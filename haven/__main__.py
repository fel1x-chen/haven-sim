"""Command-line entry point for creating, resuming and observing Haven runs."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

from . import brains, daily, developer, extensions, report, runner
from .archive import Archive
from .population import new_world


def _positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("必须是正整数")
    return n


def _parser():
    parser = argparse.ArgumentParser(prog="python -m haven", description="Haven 岛屿社会模拟器")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="新建模拟，默认通过 DeepSeek 决策")
    resume = commands.add_parser("resume", help="接着上次存档继续，保留原决策模式")
    export = commands.add_parser("report", help="离线导出既有回放")
    manage = commands.add_parser("extensions", help="查看居民需求、验证结果和审核状态")
    manage.add_argument("--ref", help="需求事件编号，如 E8")
    action = manage.add_mutually_exclusive_group()
    action.add_argument("--develop", action="store_true", help="用 DeepSeek 开发待处理或验证失败的需求")
    action.add_argument("--approve", action="store_true", help="批准通过验证的工具，次日生效")
    action.add_argument("--reject", metavar="理由", help="驳回候选工具")
    action.add_argument("--disable", metavar="理由", help="下一日停用，保留历史")
    for command in (run, resume, export, manage):
        command.add_argument("--db", type=Path, default=Path("runs/haven.db"),
                             help="SQLite 存档，默认 runs/haven.db")
    for command in (run, resume):
        command.add_argument("--rounds", type=_positive, default=3, help="推进轮数，默认 3 轮即一天")
        command.add_argument("--workers", type=_positive, default=4, help="并发模型请求数，默认 4")
        command.add_argument("--extensions", choices=["off", "review", "auto"],
                             help="停用开发、生成后人工审核或验证后自动批准，续跑时仅覆盖本次")
    run.add_argument("--population", type=_positive, default=100, help="初始人口 1 至 100，默认 100")
    run.add_argument("--seed", type=int, default=42, help="随机种子，默认 42")
    run.add_argument("--fixed", action="store_true", help="关闭自然出生和死亡")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--thinking", action="store_true", help="启用 DeepSeek 思考模式")
    mode.add_argument("--baseline", action="store_true", help="离线规则基准，不调用模型")
    export.add_argument("--output", type=Path, help="回放文件，默认与存档同名，扩展名为 .html")
    return parser


def _write_daily(folder, frame):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"day-{frame['day']:04d}.md"
    path.write_text(daily.markdown(frame["day"], frame["daily"]), encoding="utf-8")


def _progress(frame, folder):
    slot = {"am": "早", "pm": "午", "night": "晚"}[frame["slot"]]
    print(f"第 {frame['day']} 天 · {slot}　人口 {frame['population']}　"
          f"存粮 {frame['stock']} 份　事件 {len(frame['events'])} 条", flush=True)
    for event in frame["events"]:
        if event["kind"] == "extension":
            print(f"  {event['ref']} {event['name']} · {event['stage']}　{event['text']}")
    if "daily" in frame:
        _write_daily(folder, frame)
        print(f"  《世界日报》{frame['daily']['headline']}")
        if "warning" in frame["daily"]:
            print(frame["daily"]["warning"], file=sys.stderr)


def _manage(args, archive, world, metadata):
    projects = world.get("projects", {})
    edit = args.develop or args.approve or args.reject is not None or args.disable is not None
    if not args.ref and not edit:
        if not projects:
            print("尚无居民提出扩展需求。")
        for ref, p in projects.items():
            name = p.get("spec", {}).get("name", "")
            print(f"{ref} · 第 {p['day']} 天 · {p['stage']} {name}　{p['need']}")
        return
    if args.ref not in projects:
        raise ValueError("请用 --ref 指定现有需求编号。")
    if edit:
        if archive.pending():
            raise ValueError("有未结算的居民决策，请先使用 resume 完成当前轮。")
        if args.develop:
            if metadata["mode"] == "baseline":
                raise ValueError("离线基准不能调用模型开发。")
            developer.develop(world, args.ref)
        elif args.approve:
            extensions.review(world, args.ref, "approved", "维护者批准。")
        else:
            reason = (args.reject or args.disable or "").strip()
            if not reason:
                raise ValueError("请说明驳回或停用的理由。")
            extensions.review(world, args.ref, "rejected" if args.reject else "disabling", reason)
        archive.save_changes(world)
    print(json.dumps(projects[args.ref], ensure_ascii=False, indent=2))


def _print_cost(label, usages):
    if usages:
        prompt = sum(u["prompt_tokens"] for u in usages)
        completion = sum(u["completion_tokens"] for u in usages)
        print(f"{label} {len(usages)} 次　输入 {prompt} tokens　输出 {completion} tokens")


def _require_key(mode):
    if mode == "deepseek" and not os.environ.get("DEEPSEEK_API_KEY"):
        raise brains.DecisionError("请配置 DEEPSEEK_API_KEY，或用 run --baseline 做离线试验。")


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    output = getattr(args, "output", None) or args.db.with_suffix(".html")
    editions = args.db.with_name(args.db.stem + "-daily")
    if output.resolve() == args.db.resolve():
        parser.error("回放与存档必须使用不同文件。")
    create = args.command == "run"
    if create and args.population > 100:
        parser.error("初始人口上限为 100 人。")
    try:
        if create:
            metadata = {
                "mode": "baseline" if args.baseline else "deepseek",
                "model": "rules" if args.baseline else brains.MODEL,
                "population": args.population, "seed": args.seed, "thinking": args.thinking,
            }
            if not args.baseline:
                metadata["extensions"] = args.extensions or "review"
            elif args.extensions not in (None, "off"):
                parser.error("离线基准不能启用模型开发。")
            _require_key(metadata["mode"])
            world = new_world(args.population, args.seed)
            if args.fixed:
                world["demography"] = "fixed"

        with closing(Archive(args.db, create=create)) as archive:
            if create:
                archive.initialize(world, metadata)
            else:
                world, metadata = archive.load()
                if args.command == "extensions":
                    return _manage(args, archive, world, metadata)
                if args.command == "resume":
                    _require_key(metadata["mode"])

            if args.command != "report":
                print(f"Haven · {metadata['model']}　推进 {args.rounds} 轮　存档 {args.db}", flush=True)
                runner.execute(archive, args.rounds, args.workers,
                               progress=lambda frame: _progress(frame, editions), policy=args.extensions)
                world, _ = archive.load()
            usage = archive.usage()
            history = archive.history()
            if not history:
                parser.error("该存档还没有已结算的轮次，请先使用 resume。")
            if args.command == "report":
                for frame in history:
                    if "daily" in frame:
                        _write_daily(editions, frame)
            html = report.render(history, metadata)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(html, encoding="utf-8")
            print(f"累计 {len(history)} 轮　居民模型调用 {usage['calls']} 次　"
                  f"输入 {usage['prompt_tokens']} tokens　输出 {usage['completion_tokens']} tokens")
            _print_cost("扩展开发", [u for p in world.get("projects", {}).values() for u in p.get("attempts", [])])
            _print_cost("日报编辑", [f["daily_usage"] for f in history if "daily_usage" in f])
            if any("daily" in f for f in history):
                print(f"日报 {editions.resolve()}")
            print(f"回放 {output.resolve()}")
    except FileExistsError:
        parser.error(f"文件已存在，请使用 resume 或指定新存档。当前存档 {args.db}")
    except FileNotFoundError as exc:
        parser.error(f"找不到文件 {exc}")
    except (brains.DecisionError, sqlite3.Error, OSError, ValueError) as exc:
        parser.exit(1, f"Haven · {exc}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
