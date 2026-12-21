"""Read a bounded YAML configuration that contains only explicit data."""

import os
import stat
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from yaml.events import AliasEvent  # type: ignore[import-untyped]
from yaml.nodes import (  # type: ignore[import-untyped]
    MappingNode,
    Node,
    ScalarNode,
    SequenceNode,
)

_YAML_STRING = "tag:yaml.org,2002:str"


def load_local_mapping(
    path: Path, *, max_bytes: int, max_events: int
) -> dict[str, object]:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("Expected a regular YAML configuration file")
        content = file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError(f"YAML configuration exceeds the {max_bytes}-byte limit")
    try:
        decoded = content.decode("utf-8-sig")
        for index, event in enumerate(yaml.parse(decoded, Loader=yaml.SafeLoader)):
            if (
                index >= max_events
                or isinstance(event, AliasEvent)
                or getattr(event, "anchor", None) is not None
                or getattr(event, "tag", None) is not None
            ):
                raise ValueError(
                    "Expected bounded YAML without anchors or explicit tags"
                )
        root = yaml.compose(decoded, Loader=yaml.SafeLoader)
        if not isinstance(root, MappingNode):
            raise ValueError("Expected a YAML mapping")
        pending: list[Node] = [root]
        while pending:
            node = pending.pop()
            if isinstance(node, MappingNode):
                keys = set()
                for key, value in node.value:
                    if (
                        not isinstance(key, ScalarNode)
                        or key.tag != _YAML_STRING
                        or key.value in keys
                    ):
                        raise ValueError("YAML mapping keys must be unique strings")
                    keys.add(key.value)
                    pending.append(value)
            elif isinstance(node, SequenceNode):
                pending.extend(node.value)
        return dict(yaml.safe_load(decoded))
    except (UnicodeError, yaml.YAMLError, RecursionError) as error:
        raise ValueError("Could not parse UTF-8 YAML configuration") from error
