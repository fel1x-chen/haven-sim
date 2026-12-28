"""Command-line entry point for creating, resuming and observing Haven runs."""

import argparse
from contextlib import closing
from importlib.util import find_spec
import json
import os
from pathlib import Path
from random import Random
import sqlite3
import sys

from . import brains, daily, dashboard, developer, extensions, report, runner, timing
from .archive import Archive
from .population import new_world
from .verify import fork, verify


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
    check = commands.add_parser("verify", help="离线重放已存决策并逐轮核对结算，仅读取存档")
    branch = commands.add_parser("fork", help="复制已结算历史，创建独立世界")
    for command in (run, branch):
        command.add_argument("--hypotheses", action="store_true", help="实验模式，允许自拟跨日预测及修正，需要长期记忆")
    branch.add_argument("--output", type=Path, required=True, help="新存档路径")
    branch.add_argument("--turn", type=_positive, help="截至指定结算轮次，默认最后一轮")
    residents = commands.add_parser("residents", help="只读查看最近结算后的居民、模型和个人属性")
    live = commands.add_parser("dashboard", help="在本机浏览器只读观察模拟进度")
    live.add_argument("--port", type=_positive, default=8765, help="本机端口，默认 8765")
    manage = commands.add_parser("extensions", help="查看居民需求、验证结果和审核状态")
    manage.add_argument("--ref", help="需求事件编号，如 E8")
    action = manage.add_mutually_exclusive_group()
    action.add_argument("--develop", action="store_true", help="用 DeepSeek 开发待处理或验证失败的需求")
    action.add_argument("--approve", action="store_true", help="批准通过验证的工具，次日生效")
    action.add_argument("--reject", metavar="理由", help="驳回候选工具")
    action.add_argument("--disable", metavar="理由", help="下一日停用，保留历史")
    action.add_argument("--enable", action="store_true", help="次日恢复已停用的同一版本，沿用记录和余额")
    for command in (run, resume, export, manage, residents, live, check, branch):
        command.add_argument("--db", type=Path, default=Path("runs/haven.db"),
                             help="SQLite 存档，默认 runs/haven.db")
    for command in (run, resume):
        span = command.add_mutually_exclusive_group()
        span.add_argument("--rounds", type=_positive, help="推进指定轮数，含事件唤醒")
        span.add_argument("--days", type=_positive, help="推进至指定次数的夜间结算，默认一天")
        command.add_argument("--workers", type=_positive, default=4, help="DeepSeek 并发数，默认 4。本地请求串行")
        command.add_argument("--extensions", choices=["off", "review", "auto"],
                             help="停用开发、生成后人工审核或验证后自动批准，续跑时仅覆盖本次")
    run.add_argument("--population", type=_positive, default=100, help="初始人口 1 至 100，默认 100")
    run.add_argument("--seed", type=int, default=42, help="随机种子，默认 42")
    run.add_argument("--fixed", action="store_true", help="关闭自然出生和死亡")
    run.add_argument("--local-model", action="append", help="本机模型名，多模型按顺序重复指定模型、人数、端口")
    run.add_argument("--local-count", action="append", type=_positive, help="各本地模型的初始居民数，其余使用 DeepSeek")
    run.add_argument("--local-port", action="append", type=_positive, help="各模型在 127.0.0.1 的端口，单模型默认 8080")
    run.add_argument("--memory", choices=["long", "recent"], default="long", help="回忆旧事或只提供近期经历")
    run.add_argument("--no-relationships", action="store_true", help="不向居民提供往来和个人信任摘要")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--thinking", action="store_true", help="启用 DeepSeek 思考模式")
    mode.add_argument("--baseline", action="store_true", help="离线规则基准，不调用模型")
    export.add_argument("--output", type=Path, help="回放文件，默认与存档同名，扩展名为 .html")
    export.add_argument("--compare", type=Path, nargs="+", default=[], help="在同一份回放中对照其他存档")
    return parser


def _residents(world, metadata):
    print(f"居民总览 · 第 {world['day']} 天 {timing.hour(world):02d}:00 结算前 · "
          f"在世 {sum(p['alive'] for p in world['residents'].values())} 人")
    for rid, p in world["residents"].items():
        model = metadata["model"]
        if not p["alive"]:
            model = "已故"
        elif p["age"] < world["population_rules"]["adult_age"]:
            model = "尚未独立决策"
        elif local := runner.local_for(metadata, rid):
            model = "本地 · " + local["model"]
        elif metadata.get("thinking"):
            model += "（思考模式）"
        housing = (f"住处 {p['home'] or '基础住宿'}" if world.get("provisioned")
                   else f"连续缺餐 {p['days_hungry']} 晚")
        print(f"{rid} {p['name']} · {model} · {p['age']} 岁 · {p['site']} · "
              f"存粮 {p['food']} · 体力 {p['energy']} · {housing}")
        if p.get("temperament"):
            print("  " + "　".join(f"{k} {v}" for k, v in p["temperament"].items()))
        if p.get("skills"):
            print("  成功实践　" + "　".join(f"{k} {v}" for k, v in p["skills"].items()))
        if "pursuit" in p:
            print(f"  利益　{p['pursuit']['interest']}\n  取舍　{p['pursuit']['tradeoff']}")
        if p["goal"]:
            print(f"  目标　{p['goal']}")


def _write_daily(folder, frame):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"day-{frame['day']:04d}.md"
    path.write_text(daily.markdown(frame["day"], frame["daily"]), encoding="utf-8")


def _progress(frame, folder):
    print(f"第 {frame['day']} 天 · {frame['hour']:02d}:00　人口 {frame['population']}　"
          f"本轮行动 {frame['decisions']} 人　"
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
    edit = args.develop or args.approve or args.enable or args.reject is not None or args.disable is not None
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
            if metadata["mode"] in ("baseline", "local"):
                raise ValueError("离线模拟不能调用 DeepSeek 开发。")
            developer.develop(world, args.ref)
        elif args.approve:
            extensions.review(world, args.ref, "approved", "维护者批准。")
        elif args.enable:
            extensions.review(world, args.ref, "enabling", "维护者批准恢复原版本。")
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
    if mode in ("deepseek", "mixed") and not os.environ.get("DEEPSEEK_API_KEY"):
        raise brains.DecisionError("请配置 DEEPSEEK_API_KEY，或用 run --baseline 做离线试验。")


def _require_sandbox():
    if find_spec("pydantic_monty") is None:
        raise ValueError("开发或执行 Python 扩展需要先运行 python -m pip install -r requirements.txt")


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    output = getattr(args, "output", None) or args.db.with_suffix(".html")
    editions = args.db.with_name(args.db.stem + "-daily")
    if output.resolve() in {p.resolve() for p in [args.db, *getattr(args, "compare", [])]}:
        parser.error("回放与存档必须使用不同文件。")
    create = args.command == "run"
    if create and args.population > 100:
        parser.error("初始人口上限为 100 人。")
    try:
        if args.command == "dashboard":
            if args.port > 65535:
                parser.error("端口须在 1–65535 内。")
            return dashboard.serve(args.db, args.port)
        if args.command == "fork":
            turn = fork(args.db, output, args.turn, hypotheses=args.hypotheses)
            print(f"独立存档 {output} · 截至第 {turn} 轮")
            return
        if args.command == "verify":
            count, legacy = verify(args.db)
            print(f"离线核对通过 · 共 {count} 轮结算")
            if legacy:
                print("旧版存档核对行动与交流，私人反思不核对内容与结果。居民状态仅比对生死、年龄、地点、粮食和体力。")
            return
        if create:
            if args.hypotheses and (args.baseline or args.memory != "long"):
                parser.error("--hypotheses 需要模型决策和长期记忆。")
            metadata = {
                "mode": "baseline" if args.baseline else "deepseek",
                "model": "rules" if args.baseline else brains.MODEL,
                "population": args.population, "seed": args.seed, "thinking": args.thinking,
            }
            if args.hypotheses:
                metadata["hypotheses"] = True
            if args.local_model:
                counts = args.local_count or [args.population]
                ports = args.local_port or [8080]
                if not len(args.local_model) == len(counts) == len(ports):
                    parser.error("多模型请为每个 --local-model 依次指定 --local-count 和 --local-port。")
                count = sum(counts)
                if args.baseline or count > args.population or max(ports) > 65535:
                    parser.error("本地模型不能与 --baseline 同用，人数不能超过人口，端口需在 1–65535 内。")
                residents = Random(f"models:{args.seed}").sample(range(1, args.population + 1), count)
                groups = []
                for model, port, size in zip(args.local_model, ports, counts):
                    groups.append({"model": model, "port": port,
                                   "residents": sorted(f"R{i:03d}" for i in residents[:size])})
                    residents = residents[size:]
                if len(groups) == 1:
                    metadata["local"] = groups[0]
                else:
                    metadata["local_groups"] = groups
                if count == args.population:
                    if args.thinking or args.extensions not in (None, "off"):
                        parser.error("全本地模式不调用 DeepSeek 思考或工具开发。")
                    metadata.update(mode="local", model=" + ".join(args.local_model))
                else:
                    metadata["mode"] = "mixed"
            elif args.local_count or args.local_port:
                parser.error("请用 --local-model 指定本地模型。")
            if not args.baseline:
                metadata["extensions"] = args.extensions or ("off" if args.local_model else "review")
                metadata["autonomy"] = True
                metadata["grounded"] = True
            elif args.extensions not in (None, "off"):
                parser.error("离线基准不能启用模型开发。")
            _require_key(metadata["mode"])
            if metadata.get("extensions", "off") != "off":
                _require_sandbox()
            world = new_world(args.population, args.seed)
            if not args.baseline:
                world["long_memory"] = metadata["long_memory"] = args.memory == "long"
                world["relationships"] = metadata["relationships"] = not args.no_relationships
            if args.fixed:
                world["demography"] = "fixed"

        with closing(Archive(args.db, create=create)) as archive:
            if create:
                archive.initialize(world, metadata)
            else:
                world, metadata = archive.load()
                if args.command == "residents":
                    return _residents(world, metadata)
                if args.command == "extensions":
                    if args.develop:
                        _require_sandbox()
                    return _manage(args, archive, world, metadata)
                if args.command == "resume":
                    _require_key(metadata["mode"])
                    if ((args.extensions or metadata.get("extensions", "off")) != "off" or
                            any(p["stage"] in ("released", "approved") and "source" in p["spec"]
                                for p in world.get("projects", {}).values())):
                        _require_sandbox()

            if args.command != "report":
                if args.rounds is None and args.days is None:
                    args.days = 1
                span = f"{args.rounds} 轮" if args.rounds else f"{args.days} 天"
                model = metadata["model"]
                if metadata["mode"] == "mixed":
                    model += " + " + " + ".join(g["model"] for g in runner.local_groups(metadata))
                print(f"Haven · {model}　推进 {span}　存档 {args.db}", flush=True)
                runner.execute(archive, args.rounds, args.workers,
                               progress=lambda frame: _progress(frame, editions), policy=args.extensions, days=args.days)
                world, _ = archive.load()
            usage = archive.usage()
            history = archive.history()
            if not history:
                parser.error("该存档还没有已结算的轮次，请先使用 resume。")
            comparisons = []
            if args.command == "report":
                for path in args.compare:
                    with closing(Archive(path)) as other:
                        comparisons.append((other.history(), other.load()[1]))
                for frame in history:
                    if "daily" in frame:
                        _write_daily(editions, frame)
            html = report.render(history, metadata, compare=comparisons)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(html, encoding="utf-8")
            print(f"累计 {len(history)} 轮　居民模型调用 {usage['calls']} 次　"
                  f"输入 {usage['prompt_tokens']} tokens　输出 {usage['completion_tokens']} tokens")
            inputs = [c["usage"] for f in history for rid, c in f.get("choices", {}).items()
                      if "usage" in c and not runner.local_for(metadata, rid)]
            if metadata["mode"] == "mixed" or "local_groups" in metadata:
                labels = [(g, "本地" if "local" in metadata else g["model"]) for g in runner.local_groups(metadata)]
                if metadata["mode"] == "mixed":
                    labels.append((None, "DeepSeek"))
                for provider, label in labels:
                    group = [c["usage"] for f in history for rid, c in f["choices"].items()
                             if "usage" in c and runner.local_for(metadata, rid) is provider]
                    print(f"{label} 居民 {sum(u.get('calls', 1) for u in group)} 次调用　"
                          f"输入 {sum(u['prompt_tokens'] for u in group)} tokens　"
                          f"输出 {sum(u['completion_tokens'] for u in group)} tokens")
            if inputs and all("cached" in u for u in inputs):
                cached = sum(u["cached"] for u in inputs)
                total = sum(u["prompt_tokens"] for u in inputs)
                print(f"已结算居民输入　缓存命中 {cached} tokens（{cached / total:.1%}）　未命中 {total - cached} tokens")
            attempts = [u for p in world.get("projects", {}).values() for u in p.get("attempts", [])]
            _print_cost("扩展开发", [u for u in attempts if u.get("role") != "reviewer"])
            _print_cost("代码审核", [u for u in attempts if u.get("role") == "reviewer"])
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
