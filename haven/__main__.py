"""Command-line entry point for creating, resuming and observing Haven runs."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys

from . import brains, report, runner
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
    for command in (run, resume, export):
        command.add_argument("--db", type=Path, default=Path("runs/haven.db"),
                             help="SQLite 存档，默认 runs/haven.db")
    for command in (run, resume):
        command.add_argument("--rounds", type=_positive, default=3, help="推进轮数，默认 3 轮即一天")
        command.add_argument("--workers", type=_positive, default=4, help="并发模型请求数，默认 4")
    run.add_argument("--population", type=_positive, default=100, help="初始人口 1 至 100，默认 100")
    run.add_argument("--seed", type=int, default=42, help="随机种子，默认 42")
    run.add_argument("--fixed", action="store_true", help="关闭自然出生和死亡")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--thinking", action="store_true", help="启用 DeepSeek 思考模式")
    mode.add_argument("--baseline", action="store_true", help="离线规则基准，不调用模型")
    export.add_argument("--output", type=Path, help="回放文件，默认与存档同名，扩展名为 .html")
    return parser


def _progress(frame):
    slot = {"am": "早", "pm": "午", "night": "晚"}[frame["slot"]]
    print(f"第 {frame['day']} 天 · {slot}　人口 {frame['population']}　"
          f"存粮 {frame['stock']} 份　事件 {len(frame['events'])} 条", flush=True)


def _require_key(mode):
    if mode == "deepseek" and not os.environ.get("DEEPSEEK_API_KEY"):
        raise brains.DecisionError("请配置 DEEPSEEK_API_KEY，或用 run --baseline 做离线试验。")


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    output = getattr(args, "output", None) or args.db.with_suffix(".html")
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
            _require_key(metadata["mode"])
            world = new_world(args.population, args.seed)
            if args.fixed:
                world["demography"] = "fixed"

        with closing(Archive(args.db, create=create)) as archive:
            if create:
                archive.initialize(world, metadata)
            else:
                _, metadata = archive.load()
                if args.command == "resume":
                    _require_key(metadata["mode"])

            if args.command != "report":
                print(f"Haven · {metadata['model']}　推进 {args.rounds} 轮　存档 {args.db}", flush=True)
                runner.execute(archive, args.rounds, args.workers, progress=_progress)
            usage = archive.usage()
            history = archive.history()
            if not history:
                parser.error("该存档还没有已结算的轮次，请先使用 resume。")
            html = report.render(history, metadata)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(html, encoding="utf-8")
            print(f"累计 {len(history)} 轮　模型调用 {usage['calls']} 次　"
                  f"输入 {usage['prompt_tokens']} tokens　输出 {usage['completion_tokens']} tokens")
            print(f"回放 {output.resolve()}")
    except FileExistsError:
        parser.error(f"文件已存在，请使用 resume 或指定新存档。当前存档 {args.db}")
    except FileNotFoundError as exc:
        parser.error(f"找不到文件 {exc}")
    except (brains.DecisionError, sqlite3.Error, OSError) as exc:
        parser.exit(1, f"Haven · {exc}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
