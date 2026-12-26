"""Run a small Python module in a fresh, unprivileged Monty session."""

import ast
import json
from pathlib import Path
import sys
import sysconfig

from .rules import RuleError


_BINARY = Path(sysconfig.get_path("scripts")) / ("monty.exe" if sys.platform == "win32" else "monty")
_LIMITS = {"max_memory": 8_000_000, "max_feed_duration_secs": 0.1,
           "max_recursion_depth": 48, "max_suspensions": 4}
_FUNCTIONS = frozenset("""
    abs all any bool dict enumerate int len list max min range reversed round sorted str sum tuple zip
    isinstance
""".split())


def check_source(source):
    if not isinstance(source, str) or not 1 <= len(source.encode()) <= 12_000:
        raise RuleError("source must be 1..12000 bytes of Python")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise RuleError(f"invalid Python: {str(exc)[:180]}") from exc
    functions = {}
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list or fn.name in functions:
            raise RuleError("only undecorated function definitions are allowed at module level")
        functions[fn.name] = fn
    if "apply" not in functions:
        raise RuleError("define apply(ctx, state, op, args)")
    params = functions["apply"].args
    if [a.arg for a in params.args] != ["ctx", "state", "op", "args"] or (
            params.posonlyargs or params.kwonlyargs or params.defaults or params.vararg or params.kwarg):
        raise RuleError("expected apply(ctx, state, op, args)")
    helpers = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    # Limit the language to deterministic data processing. Isolation comes from the VM.
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef,
                             ast.AsyncFunctionDef, ast.With, ast.AsyncWith, ast.Set, ast.SetComp)):
            raise RuleError(f"unsupported Python: {type(node).__name__}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise RuleError(f"unsupported attribute: {node.attr}")
        if isinstance(node, ast.Call):
            call = node.func
            if isinstance(call, ast.Name) and (call.id in _FUNCTIONS or call.id in helpers):
                continue
            if not isinstance(call, ast.Attribute):
                raise RuleError(f"unsupported call on line {node.lineno}")


def run(source, ctx, state, op, args):
    from pydantic_monty import Monty, MontyError

    check_source(source)
    code = source + "\nimport json as _json\n_json.dumps(apply(_ctx, _state, _op, _args))"
    data = {"_ctx": ctx, "_state": state, "_op": op, "_args": args}
    try:
        with Monty(binary_path=str(_BINARY), max_processes=1, request_timeout=2) as pool:
            with pool.checkout(limits=_LIMITS) as session:
                raw = session.feed_run(code, inputs=data)
    except MontyError as exc:
        raise RuleError(f"sandbox: {str(exc)[:240]}") from exc
    if not isinstance(raw, str) or len(raw.encode()) > 16_384:
        raise RuleError("sandbox result exceeds 16 KiB")
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise RuleError("sandbox returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise RuleError("return an object")
    return value
