import re
from collections.abc import Iterator

from lens_core.models import CodeEntity, QoS
from tree_sitter import Node

_ROS_SEGMENT = r"[A-Za-z_][A-Za-z0-9_]*"
_ROS_NODE = re.compile(_ROS_SEGMENT)
_ROS_NAMESPACE = re.compile(rf"(?:/{_ROS_SEGMENT})+")


def qualify_node_name(name: str, namespace: str) -> str:
    if _ROS_NODE.fullmatch(name) and (
        namespace in {"", "/"} or _ROS_NAMESPACE.fullmatch(namespace)
    ):
        return f"{namespace.rstrip('/')}/{name}"
    return name


def text(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8")


def descendants(root: Node) -> Iterator[Node]:
    nodes = [root]
    while nodes:
        node = nodes.pop()
        yield node
        nodes.extend(reversed(node.named_children))


def nonnegative_int(value: str) -> int | None:
    if len(value) > 32:
        return None
    try:
        number = int(value, 0)
    except ValueError:
        return None
    return number if number >= 0 else None


def sensor_qos() -> QoS:
    return QoS(
        history="keep_last", depth=5, reliability="best_effort", durability="volatile"
    )


def entity(
    kind: str,
    anchor: Node,
    file: str,
    enclosing: str,
    expression: str,
    resolved: str | None,
    *,
    confidence: float,
    msg_type: str | None = None,
    qos: QoS | None = None,
    callback_group: str | None = None,
) -> CodeEntity:
    return CodeEntity(
        kind=kind,
        name_expr=expression,
        resolved_name=resolved,
        msg_type=msg_type,
        qos=qos,
        callback_group=callback_group,
        file=file,
        line=anchor.start_point.row + 1,
        col=anchor.start_point.column + 1,
        enclosing=enclosing,
        dynamic=resolved is None,
        confidence=confidence,
    )
