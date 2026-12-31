# SPDX-License-Identifier: Apache-2.0
"""Independent reader for the catalog's timing expressions and bound endpoints."""
import ast
from fractions import Fraction as Q
import operator
import re

import yaml


def seconds(expr, names):
    scales = {"ns": 10**9, "us": 10**6, "ms": 1000, "s": 1}
    def replace(m):
        q = Q(m[1])/scales[m[2]]
        return f"({q.numerator}/{q.denominator})"
    text = re.sub(r"\b(\d+(?:\.\d+)?)(ns|us|ms|s)\b", replace, str(expr))
    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return Q(node.value)
        if isinstance(node, ast.Name):
            return names[node.id]
        if isinstance(node, ast.BinOp):
            operations = {ast.Add: operator.add, ast.Sub: operator.sub,
                          ast.Mult: operator.mul, ast.Div: operator.truediv}
            return operations[type(node.op)](visit(node.left), visit(node.right))
        raise ValueError(f"unhandled expression: {text}")
    return visit(ast.parse(text, mode="eval").body)


def endpoint(text, default="first"):
    line, direction, *level = text.split()
    return f"{line} {direction} {level[0] if level else default}"


def check_source(text, p):
    src = yaml.safe_load(text)
    names = {}
    for name, expr in (src.get("const") or {}).items():
        names[name] = seconds(expr, names)
    expected, conditions = [], []
    for name, rule in src["rules"].items():
        if name in p.refused:
            continue
        if p.idx[name] != len(expected):
            raise ValueError(f"{name}: changed slot")
        kind = "min" if "min" in rule else "max"
        start, stop = rule["from"], rule["to"]
        expected.append((kind, rule[kind], endpoint(start, "last"), endpoint(stop)))
        raw = rule.get("when", [])
        checks = raw[:] if isinstance(raw, list) else [raw]
        if "at" in rule and rule["at"].split()[:2] != stop.split()[:2]:
            checks.insert(0, " ".join(start.split()[:2])+" before "+" ".join(stop.split()[:2]))
        for s in checks:
            if " before " in s:
                a,b = s.split(" before ")
                cond = ("min","0ns",endpoint(a),endpoint(b))
            else:
                pair, limit = s.split(" at ")
                a,b = pair.split(" -> ")
                op, value = limit.split(maxsplit=1)
                cond = ({"least":"min","most":"max"}[op],value,endpoint(a),endpoint(b))
            if cond not in conditions:
                conditions.append(cond)
    slots = {i: (kind, 16*60_000_000*seconds(t,names), start,stop)
             for i,(kind,t,start,stop) in enumerate(expected+conditions)}
    if slots != p.asmb.bound_ends:
        raise ValueError(f"{src['name']}: YAML and assembled endpoints/limits disagree")
