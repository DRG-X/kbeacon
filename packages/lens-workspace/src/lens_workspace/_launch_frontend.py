"""Read literal XML and YAML launch entities with source locations."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field
from xml.parsers import expat

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from yaml.tokens import AliasToken, AnchorToken, TagToken

MAX_LAUNCH_BYTES = 256 * 1024
_XML_LINE_END = re.compile(rb"\r\n|\r|\n")
_XML_START_TAG = re.compile(rb"<[^\s/>]+")
_XML_ATTRIBUTE = re.compile(rb"""\s+([^\s=/>]+)\s*=\s*(['"])[\s\S]*?\2""")


@dataclass
class LaunchTag:
    name: str
    attributes: dict[str, str]
    line: int
    col: int
    children: list["LaunchTag"] = field(default_factory=list)
    executable_anchor: tuple[int, int] | None = None


def _xml_executable_anchor(
    content: bytes, tag_offset: int, tag_col: int, lines: list[int]
) -> tuple[int, int] | None:
    # Expat validates the XML and supplies the byte offset of the opening tag.
    tag = _XML_START_TAG.match(content, tag_offset)
    if tag is None:
        return None
    offset = tag.end()
    while attribute := _XML_ATTRIBUTE.match(content, offset):
        if attribute[1] == b"exec":
            quote = attribute.start(2)
            line = bisect_right(lines, quote)
            start = max(lines[line - 1], tag_offset)
            first_col = tag_col if start == tag_offset else 1
            try:
                col = first_col + len(content[start:quote].decode("utf-8"))
            except UnicodeDecodeError:
                return None
            return line, col
        offset = attribute.end()
    return None


def read_xml_launch(content: bytes) -> LaunchTag:
    parser = expat.ParserCreate(namespace_separator=" ")
    stack: list[LaunchTag] = []
    root = None
    lines = [0, *(item.end() for item in _XML_LINE_END.finditer(content))]

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal root
        node = LaunchTag(
            name, attributes, parser.CurrentLineNumber, parser.CurrentColumnNumber + 1
        )
        if name == "node" and "exec" in attributes:
            node.executable_anchor = _xml_executable_anchor(
                content, parser.CurrentByteIndex, node.col, lines
            )
        if stack:
            stack[-1].children.append(node)
        else:
            root = node
        stack.append(node)

    def end(_name: str) -> None:
        stack.pop()

    def doctype(*_arguments: object) -> None:
        raise ValueError("DOCTYPE declarations are disabled for launch files")

    def text(value: str) -> None:
        if value.strip():
            raise ValueError("Launch values must use XML attributes")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.StartDoctypeDeclHandler = doctype
    parser.CharacterDataHandler = text
    parser.Parse(content, True)
    if root is None or root.name != "launch":
        raise ValueError("An XML launch file must have a launch root")
    return root


def _mapping(node: Node) -> tuple[tuple[ScalarNode, Node], ...]:
    if not isinstance(node, MappingNode):
        raise ValueError("A launch action must use a mapping")
    pairs = []
    names: set[str] = set()
    for key, item in node.value:
        if (
            not isinstance(key, ScalarNode)
            or key.tag != "tag:yaml.org,2002:str"
            or key.value in names
        ):
            raise ValueError("Launch mapping keys must be distinct strings")
        names.add(key.value)
        pairs.append((key, item))
    return tuple(pairs)


def _yaml_tag(key: ScalarNode, content: str, node: Node) -> LaunchTag:
    tag = LaunchTag(key.value, {}, key.start_mark.line + 1, key.start_mark.column + 1)
    if key.value not in {"node", "remap", "param"}:
        return tag
    for attribute, value in _mapping(node):
        name = attribute.value
        if name in {"remap", "param"} and isinstance(value, SequenceNode):
            tag.children.extend(
                _yaml_tag(attribute, content, child) for child in value.value
            )
        elif (
            name == "value"
            and key.value == "param"
            and isinstance(value, (ScalarNode, SequenceNode))
        ):
            tag.attributes[name] = content[
                value.start_mark.index : value.end_mark.index
            ]
        elif isinstance(value, ScalarNode) and (
            name not in {"pkg", "exec", "name", "namespace", "from", "to"}
            or value.tag == "tag:yaml.org,2002:str"
        ):
            tag.attributes[name] = value.value
            if (
                key.value == "node"
                and name == "exec"
                and value.style in {None, "'", '"'}
            ):
                tag.executable_anchor = (
                    value.start_mark.line + 1,
                    value.start_mark.column + 1,
                )
        else:
            tag.children.append(
                LaunchTag(
                    name,
                    {},
                    attribute.start_mark.line + 1,
                    attribute.start_mark.column + 1,
                )
            )
    return tag


def read_yaml_launch(content: bytes) -> tuple[LaunchTag, ...]:
    source = content.decode("utf-8-sig")
    if any(
        isinstance(token, (AliasToken, AnchorToken, TagToken))
        for token in yaml.scan(source)
    ):
        raise ValueError(
            "Aliases, anchors and explicit YAML tags require launch evaluation"
        )
    document = yaml.compose(source, Loader=yaml.SafeLoader)
    if document is None:
        raise ValueError("An empty YAML file is not a launch file")
    top = _mapping(document)
    if (
        len(top) != 1
        or top[0][0].value != "launch"
        or not isinstance(top[0][1], SequenceNode)
    ):
        raise ValueError("A YAML launch file must contain one list of launch actions")
    tags = []
    for action in top[0][1].value:
        pairs = _mapping(action)
        if len(pairs) != 1:
            raise ValueError("A launch action must declare a single action name")
        key, item = pairs[0]
        tags.append(_yaml_tag(key, source, item))
    return tuple(tags)


def read_frontend_launch(content: bytes, *, xml: bool) -> tuple[LaunchTag, ...]:
    return (
        tuple(read_xml_launch(content).children) if xml else read_yaml_launch(content)
    )
