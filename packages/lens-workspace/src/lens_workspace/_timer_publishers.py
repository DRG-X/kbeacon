"""Link literal rclpy timers to a directly called, uniquely owned publisher."""

import ast
import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from ._concurrency_py import _argument, _attribute, _member_assignments, _unpacked
from ._python import PythonBindings, _writes

_NODE = "rclpy.node.Node"
_OVERRIDES = {
    "create_publisher",
    "create_timer",
    "__getattribute__",
    "__getattr__",
    "__setattr__",
}
_CONDITIONAL = (
    ast.If,
    ast.IfExp,
    ast.Match,
    ast.Try,
    ast.For,
    ast.While,
    ast.With,
    ast.Return,
    ast.Raise,
    ast.Yield,
    ast.YieldFrom,
    ast.Lambda,
)


@dataclass(frozen=True)
class TimerPublisher:
    file: str
    publisher_line: int
    publisher_col: int
    line: int
    col: int
    period_s: float


def _publishers(callback: ast.FunctionDef) -> Iterator[str]:
    if callback.decorator_list or any(
        isinstance(node, _CONDITIONAL) for node in ast.walk(callback)
    ):
        return
    for statement in callback.body:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            target = statement.value.func
            if isinstance(target, ast.Attribute) and target.attr == "publish":
                member = _attribute(target.value)
                if member is not None:
                    yield member


def timer_publishers(source: bytes, path: str) -> Iterator[TimerPublisher]:
    try:
        module = ast.parse(source.decode("utf-8"))
    except (ValueError, SyntaxError, RecursionError):
        return
    bindings = PythonBindings(module)
    for cls in module.body:
        if (
            not isinstance(cls, ast.ClassDef)
            or len(cls.bases) != 1
            or bindings.qualified(cls.bases[0]) != _NODE
            or cls.decorator_list
            or cls.keywords
            or _OVERRIDES & _writes(ast.walk(cls)).keys()
        ):
            continue
        methods = {
            item.name: item for item in cls.body if isinstance(item, ast.FunctionDef)
        }
        constructor = methods.get("__init__")
        if constructor is None or constructor.decorator_list:
            continue
        usages = Counter(
            node.attr
            for node in ast.walk(cls)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Load)
            and _attribute(node) is not None
        )
        members = dict(_member_assignments(cls, constructor))
        for timer in members.values():
            if (
                _attribute(timer.func) != "create_timer"
                or _unpacked(timer)
                or len(timer.args) > 3
                or any(
                    keyword.arg
                    not in {"timer_period_sec", "callback", "callback_group"}
                    for keyword in timer.keywords
                )
            ):
                continue
            period = _argument(timer, "timer_period_sec", 0)
            if (
                not isinstance(period, ast.Constant)
                or type(period.value) not in {int, float}
                or not 0 < period.value <= 60
                or not math.isfinite(period.value)
            ):
                continue
            callback_name = _attribute(_argument(timer, "callback", 1))
            if (
                callback_name is None
                or usages[callback_name] != 1
                or callback_name not in methods
            ):
                continue
            publishing = tuple(_publishers(methods[callback_name]))
            if len(publishing) != 1 or usages[publishing[0]] != 1:
                continue
            publisher = members.get(publishing[0])
            if (
                publisher is None
                or _attribute(publisher.func) != "create_publisher"
                or _unpacked(publisher)
            ):
                continue
            yield TimerPublisher(
                path,
                publisher.lineno,
                publisher.col_offset + 1,
                timer.lineno,
                timer.col_offset + 1,
                float(period.value),
            )
