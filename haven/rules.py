"""Declarative operations on an extension's own public records."""

import operator
import re


class RuleError(ValueError):
    """An invalid rule or rejected invocation, with no changes committed."""


_COMPARE = {"==": operator.eq, "!=": operator.ne, ">": operator.gt,
            ">=": operator.ge, "<": operator.lt, "<=": operator.le}
_OP_KEYS = {"description", "from", "to", "by", "inputs", "set", "guards"}


def _require(condition, error):
    if not condition:
        raise RuleError(error)


def _identifier(value):
    return isinstance(value, str) and re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,39}", value)


def _text(value, limit=160):
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())


def _integer(value):
    return type(value) is int and 0 <= value <= 1_000_000


def _check_expression(expr, op, fields, numeric=False):
    if isinstance(expr, list):
        _require(len(expr) == 3 and expr[0] in ("+", "-")
                 and not any(isinstance(x, list) for x in expr[1:]), "invalid_arithmetic")
        for operand in expr[1:]:
            _check_expression(operand, op, fields, numeric=True)
        return
    if _integer(expr) or expr == "$day":
        return
    _require(_text(expr), "invalid_expression")
    if expr.startswith("$old."):
        _require(op["from"] != "new" and expr[5:] in fields, "invalid_old_field")
    elif expr.startswith("$arg."):
        key = expr[5:]
        _require(key == "id" or key in op["inputs"], "invalid_argument")
        _require(not numeric or op["inputs"].get(key) == "int", "integer_required")
    else:
        _require(not expr.startswith("$") or expr in ("$actor", "$site"), "invalid_expression")
        _require(not numeric, "integer_required")


def validate(spec):
    _require(isinstance(spec, dict) and spec.keys() == {"name", "description", "operations"},
             "spec must contain exactly name, description and operations")
    _require(_identifier(spec["name"]) and _text(spec["description"], 240), "invalid spec name or description")
    ops = spec["operations"]
    _require(isinstance(ops, dict) and 1 <= len(ops) <= 12, "invalid_operations")
    fields = {"state", "owner"}
    roles = set()
    for name, op in ops.items():
        _require(isinstance(op, dict) and op.keys() == _OP_KEYS and _text(op["description"], 240)
                 and all(_identifier(x) for x in (name, op["from"], op["to"], op["by"]))
                 and op["to"] != "new", "invalid_operation")
        for key in ("inputs", "set"):
            table = op[key]
            _require(isinstance(table, dict) and len(table) <= 12 and all(map(_identifier, table)),
                     "invalid_fields")
        _require("id" not in op["inputs"] and all(t in ("int", "text", "resident")
                 for t in op["inputs"].values()), "invalid_inputs")
        _require(not {"owner", "state"}.intersection(op["set"]), "reserved_field")
        _require(op["from"] != "new" or op["by"] == "any", "invalid_creator")
        _require(isinstance(op["guards"], list) and len(op["guards"]) <= 12, "invalid_guards")
        fields.update(op["set"])
        if op["by"] not in ("any", "owner"):
            roles.add(op["by"])

    _require(any(op["from"] == "new" for op in ops.values()), "missing_creation")
    _require(roles <= fields - {"state"}, "invalid_role")
    for op in ops.values():
        for field, expr in op["set"].items():
            _check_expression(expr, op, fields)
            if field in roles:
                _require(expr == "$actor" or isinstance(expr, str) and expr.startswith("$arg.")
                         and op["inputs"].get(expr[5:]) == "resident", "invalid_role_source")
        for guard in op["guards"]:
            _require(isinstance(guard, list) and len(guard) == 3 and isinstance(guard[1], str)
                     and guard[1] in _COMPARE, "invalid_guard")
            for expr in (guard[0], guard[2]):
                _check_expression(expr, op, fields, numeric=guard[1] not in ("==", "!="))


def arguments(spec, operation, args, actor, active):
    _require(isinstance(actor, str) and actor in active, "inactive")
    _require(isinstance(operation, str) and operation in spec["operations"], "unknown_operation")
    op = spec["operations"][operation]
    _require(isinstance(args, dict) and args.keys() == {"id", *op["inputs"]}
             and _text(args["id"], 64), "invalid_arguments")
    for key, kind in op["inputs"].items():
        value = args[key]
        if kind == "resident":
            _require(isinstance(value, str) and value in active, "invalid_resident")
        else:
            _require(_integer(value) if kind == "int" else _text(value), "invalid_argument")

    return op


def apply(spec, records, operation, args, *, actor, day, site, active):
    """Evaluate a validated rule against one pre-action record and commit once."""
    op = arguments(spec, operation, args, actor, active)
    rid = args["id"]
    old = records.get(rid)
    if op["from"] == "new":
        _require(old is None, "record_exists")
        old = {"owner": actor}
    else:
        _require(old is not None, "missing_record")
        _require(old["state"] == op["from"], "wrong_state")
        _require(op["by"] == "any" or old.get(op["by"]) == actor, "not_authorized")

    def read(expr):
        if isinstance(expr, list):
            sign, x, y = expr
            a, b = read(x), read(y)
            _require(_integer(a) and _integer(b), "integer_required")
            result = a + b if sign == "+" else a - b
            _require(_integer(result), "integer_out_of_range")
            return result
        if type(expr) is int or not expr.startswith("$"):
            return expr
        if expr.startswith("$arg."):
            return args[expr[5:]]
        if expr.startswith("$old."):
            _require(expr[5:] in old, "missing_field")
            return old[expr[5:]]
        return {"$actor": actor, "$day": day, "$site": site}[expr]

    for left, cmp, right in op["guards"]:
        a, b = read(left), read(right)
        if cmp not in ("==", "!="):
            _require(_integer(a) and _integer(b), "integer_required")
        _require(_COMPARE[cmp](a, b), "guard_failed")
    updates = {field: read(expr) for field, expr in op["set"].items()}
    record = {**old, **updates, "state": op["to"]}
    # The public catalogue reads records in last-update order.
    records.pop(rid, None)
    records[rid] = record
    return {rid: record.copy()}
