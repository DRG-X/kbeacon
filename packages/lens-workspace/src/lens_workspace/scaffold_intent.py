"""Resolve a single offline scaffold request into the existing preview inputs."""

import re
from typing import cast, get_args

from lens_workspace._infrastructure_scaffold import INFRASTRUCTURE_TEMPLATES
from lens_workspace.authoring import PatchSafetyError
from lens_workspace.authoring_scaffold import (
    PERIOD_TEMPLATES,
    ScaffoldLanguage,
    ScaffoldSpec,
    ScaffoldTemplate,
)

_TEMPLATES = frozenset(get_args(ScaffoldTemplate))
_LANGUAGE_NEUTRAL: dict[str, ScaffoldTemplate] = {
    "interface package": "interfaces_pkg",
    "interfaces package": "interfaces_pkg",
    "ros 2 interface package": "interfaces_pkg",
    "launch file": "launch_py",
    "python launch file": "launch_py",
    "parameter yaml": "params_yaml",
    "parameters yaml": "params_yaml",
    "yaml parameter file": "params_yaml",
    "launch test": "launch_test",
    "dockerfile": "dockerfile",
    "devcontainer": "devcontainer",
    "github workflow": "github_ci",
}
_SELECTABLE_LANGUAGE: dict[str, ScaffoldTemplate] = {
    "service server": "service_server",
    "service client": "service_client",
    "action server": "action_server",
    "action client": "action_client",
    "service_server": "service_server",
    "service_client": "service_client",
    "action_server": "action_server",
    "action_client": "action_client",
}
_FIXED_LANGUAGE: dict[tuple[str, str], ScaffoldTemplate] = {
    ("node", "python"): "node_py",
    ("node", "cpp"): "node_cpp",
    ("lifecycle node", "python"): "lifecycle_py",
    ("lifecycle node", "cpp"): "lifecycle_cpp",
    ("composable node", "cpp"): "composable_cpp",
    ("component", "cpp"): "composable_cpp",
}
_LANGUAGE: dict[str, ScaffoldLanguage] = {
    "python": "python",
    "rclpy": "python",
    "cpp": "cpp",
    "c++": "cpp",
    "rclcpp": "cpp",
}
_LANGUAGE_WORD = r"(?:python|rclpy|c\+\+|cpp|rclcpp)"
_LANGUAGE_FIRST = re.compile(rf"({_LANGUAGE_WORD}) (.+)")
_LANGUAGE_LAST = re.compile(rf"(.+) (?:in|using) ({_LANGUAGE_WORD})")
_PREFIX = r"(?:please +)?(?:(?:create|generate|scaffold|make|add|build)(?: +me)? +)?(?:an? +)?"
_NAME = r"(?P<quote>[\"'`]?)(?P<name>[a-z][a-z0-9_]{0,63})(?P=quote)(?= |,|$)"
_NAMED_REQUEST = re.compile(
    rf"{_PREFIX}(?P<kind>[a-z][a-z0-9_+ -]{{0,79}}?) +(?:named|called) +{_NAME}(?P<tail>.*)",
    re.IGNORECASE | re.ASCII,
)
_ID_REQUEST = re.compile(
    rf"{_PREFIX}(?P<kind>{'|'.join(sorted(_TEMPLATES))}) +{_NAME}(?P<tail>.*)",
    re.IGNORECASE | re.ASCII,
)
_NAMESPACE = re.compile(
    r"(?:(?:in|under)(?: (?:the )?namespace)?|(?:with|using) namespace) "
    r"(?P<quote>[\"'`]?)(?P<namespace>(?:/[a-z_][a-z0-9_]*){1,12}|/)"
    r"(?P=quote)(?= |,|$)",
    re.IGNORECASE | re.ASCII,
)
_MILLISECONDS = r"(?P<period>[0-9]{1,8}) *(?:ms|milliseconds?)(?= |,|$)"
_PERIOD_CLAUSES = (
    re.compile(
        rf"(?:with )?(?:an? )?(?:(?:heartbeat|request|polling) )?(?:period(?: of)?|every) {_MILLISECONDS}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"with (?:an? )?{_MILLISECONDS} (?:heartbeat |request |polling )?period(?= |,|$)",
        re.IGNORECASE,
    ),
)
_SEPARATOR = re.compile(r"^(?:, *(?:and +)?|and +)", re.IGNORECASE)


def _resolve_kind(phrase: str) -> tuple[ScaffoldTemplate, ScaffoldLanguage | None]:
    kind = phrase.lower().replace("-", " ")
    if kind in _TEMPLATES:
        return cast(ScaffoldTemplate, kind), None
    neutral = _LANGUAGE_NEUTRAL.get(kind)
    if neutral is not None:
        return neutral, None

    language = None
    if first := _LANGUAGE_FIRST.fullmatch(kind):
        token, kind = first.groups()
        language = _LANGUAGE[token]
    elif last := _LANGUAGE_LAST.fullmatch(kind):
        kind, token = last.groups()
        language = _LANGUAGE[token]
    if kind in _SELECTABLE_LANGUAGE:
        return _SELECTABLE_LANGUAGE[kind], language
    if language is not None and (template := _FIXED_LANGUAGE.get((kind, language))):
        return template, None
    raise PatchSafetyError("Choose one supported scaffold type and its language")


def _qualifiers(tail: str) -> tuple[str | None, int | None]:
    namespace = None
    period = None
    rest = tail.strip()
    while rest:
        rest = _SEPARATOR.sub("", rest, count=1)
        if match := _NAMESPACE.match(rest):
            if namespace is not None:
                raise PatchSafetyError("Specify only one scaffold namespace")
            namespace = match["namespace"]
        else:
            match = next(
                (
                    found
                    for pattern in _PERIOD_CLAUSES
                    if (found := pattern.match(rest))
                ),
                None,
            )
            if match is None:
                raise PatchSafetyError(
                    "Scaffold prompts support a namespace and a period in milliseconds"
                )
            if period is not None:
                raise PatchSafetyError("Specify only one scaffold period")
            period = int(match["period"])
            if not 1 <= period <= 86_400_000:
                raise PatchSafetyError(
                    "Scaffold period must be 1 to 86400000 milliseconds"
                )
        rest = rest[match.end() :].strip()
    return namespace, period


def parse_scaffold_intent(prompt: str, *, directory: str | None = None) -> ScaffoldSpec:
    """Parse a supported single-sentence request without running or modifying files.

    The existing renderer still validates the package name, reserved targets and
    caller-supplied destination before producing preview bytes.
    """
    if len(prompt) > 512 or any(not character.isprintable() for character in prompt):
        raise PatchSafetyError("Use one scaffold request of up to 512 characters")
    text = " ".join(prompt.strip().removesuffix(".").split())
    match = _NAMED_REQUEST.fullmatch(text) or _ID_REQUEST.fullmatch(text)
    if match is None or not match["name"].islower():
        raise PatchSafetyError(
            "Specify a supported scaffold and a lowercase package name"
        )
    template, language = _resolve_kind(match["kind"])
    namespace, period = _qualifiers(match["tail"])
    if period is not None and template not in PERIOD_TEMPLATES:
        raise PatchSafetyError("This scaffold has no configurable period")
    if namespace is not None and template == "interfaces_pkg":
        raise PatchSafetyError("Interface definitions have no node namespace")
    if namespace is not None and template in INFRASTRUCTURE_TEMPLATES:
        raise PatchSafetyError("Infrastructure templates have no node namespace")

    return ScaffoldSpec(
        template=template,
        package_name=match["name"],
        namespace=namespace or "",
        period_ms=period if period is not None else 1000,
        language=language,
        directory=directory,
    )
