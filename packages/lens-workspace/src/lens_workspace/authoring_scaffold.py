"""Render deterministic scaffolds from reviewed local templates without writing files."""

import json
import keyword
import re
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal

from jinja2 import Environment, PackageLoader, StrictUndefined

from lens_workspace._infrastructure_scaffold import (
    INFRASTRUCTURE_TEMPLATES,
    ScaffoldDistro,
    infrastructure_templates,
)
from lens_workspace.authoring import PatchSafetyError, _path

if TYPE_CHECKING:
    from lens_workspace.conventions import WorkspaceConventions

ScaffoldTemplate = Literal[
    "node_py",
    "node_cpp",
    "lifecycle_py",
    "lifecycle_cpp",
    "composable_cpp",
    "service_server",
    "service_client",
    "action_server",
    "action_client",
    "interfaces_pkg",
    "launch_py",
    "params_yaml",
    "launch_test",
    "dockerfile",
    "devcontainer",
    "github_ci",
]
ScaffoldLanguage = Literal["python", "cpp"]
TestLayout = Literal["test", "tests"]
PeriodKey = Literal["period_ms", "periodMs", "PeriodMs"]
NamingStyle = Literal["snake_case", "camelCase", "PascalCase"]

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_NAMESPACE = re.compile(r"(?:/[A-Za-z_][A-Za-z0-9_]*){1,12}\Z")
_EMAIL = re.compile(r"[^\s@<>]+@[^\s@<>]+\Z")
_PYTHON_PACKAGES = {"node_py", "lifecycle_py"}
_CPP_PACKAGES = {"node_cpp", "lifecycle_cpp", "composable_cpp"}
HEARTBEAT_TEMPLATES = _PYTHON_PACKAGES | _CPP_PACKAGES
MAX_PUBLISHER_DEPTH = (1 << 31) - 1
MAX_HEARTBEAT_CYCLE_LENGTH = (1 << 31) - 1
_SERVICE_TEMPLATES = {"service_server", "service_client"}
_ACTION_TEMPLATES = {"action_server", "action_client"}
_SOURCE_TEMPLATES = HEARTBEAT_TEMPLATES | _SERVICE_TEMPLATES | _ACTION_TEMPLATES
_TEST_TEMPLATES = (
    _PYTHON_PACKAGES
    | _CPP_PACKAGES
    | _SERVICE_TEMPLATES
    | _ACTION_TEMPLATES
    | {"interfaces_pkg", "launch_test"}
)
PERIOD_TEMPLATES = HEARTBEAT_TEMPLATES | {
    "service_client",
    "action_client",
    "params_yaml",
}
_PERIOD_KEYS: dict[str, PeriodKey] = {
    "snake_case": "period_ms",
    "camelCase": "periodMs",
    "PascalCase": "PeriodMs",
}
_RESERVED_CMAKE_TARGETS = {"all", "clean", "install", "package", "test"}
_DEFAULT_DESCRIPTION = "A local ROS 2 node."


@dataclass(frozen=True)
class ScaffoldSpec:
    template: ScaffoldTemplate
    package_name: str
    node_name: str | None = None
    directory: str | None = None
    namespace: str = ""
    period_ms: int = 1000
    description: str = _DEFAULT_DESCRIPTION
    maintainer: str = "Maintainer"
    maintainer_email: str = "maintainer@example.invalid"
    language: ScaffoldLanguage | None = None
    distro: ScaffoldDistro | None = None
    test_layout: TestLayout | None = None
    period_key: PeriodKey | None = None
    publisher_depth: int | None = None
    source_naming: NamingStyle | None = None
    heartbeat_text: str | None = None
    heartbeat_cycle_length: int | None = None


def with_workspace_conventions(
    spec: ScaffoldSpec,
    root: Path,
    *,
    observed: "WorkspaceConventions | None" = None,
) -> ScaffoldSpec:
    """Resolve omitted scaffold choices when workspace evidence is consistent."""
    infer_language = spec.language is None and spec.template in (
        _SERVICE_TEMPLATES | _ACTION_TEMPLATES
    )
    infer_test_layout = spec.test_layout is None and spec.template in _TEST_TEMPLATES
    infer_period_key = spec.period_key is None and spec.template in PERIOD_TEMPLATES
    infer_depth = spec.publisher_depth is None and spec.template in HEARTBEAT_TEMPLATES
    infer_source = spec.source_naming is None and spec.template in _SOURCE_TEMPLATES
    if not (
        infer_language
        or infer_test_layout
        or infer_period_key
        or infer_depth
        or infer_source
    ):
        return spec
    from lens_workspace.conventions import detect_workspace_conventions
    from lens_workspace.scanner import scan_workspace

    conventions = observed or detect_workspace_conventions(scan_workspace(root))
    language = conventions.scaffold_language if infer_language else spec.language
    cpp_source = spec.template in _CPP_PACKAGES or language == "cpp"
    return replace(
        spec,
        language=language,
        test_layout=conventions.test_layout if infer_test_layout else spec.test_layout,
        period_key=_PERIOD_KEYS.get(conventions.parameter_naming or "")
        if infer_period_key
        else spec.period_key,
        publisher_depth=conventions.publisher_depth
        if infer_depth
        else spec.publisher_depth,
        source_naming=(
            conventions.cpp_naming if cpp_source else conventions.python_naming
        )
        if infer_source
        else spec.source_naming,
    )


def _validate(
    spec: ScaffoldSpec, *, python_package: bool, cpp_package: bool
) -> tuple[PurePosixPath, str, str]:
    node = spec.package_name if spec.node_name is None else spec.node_name
    for name in (spec.package_name, node):
        if not _IDENTIFIER.fullmatch(name) or keyword.iskeyword(name):
            raise PatchSafetyError(
                "Package and node names must be ROS-style lowercase identifiers"
            )
    if spec.package_name == "test" and python_package:
        raise PatchSafetyError(
            "The name 'test' conflicts with the ament_python test directory"
        )
    # CMake reserves common target names even though ROS accepts them as node names.
    if cpp_package and node in _RESERVED_CMAKE_TARGETS:
        raise PatchSafetyError("The node name is reserved by CMake")
    if (
        spec.template == "interfaces_pkg"
        and spec.package_name in _RESERVED_CMAKE_TARGETS
    ):
        raise PatchSafetyError("The interface package name is reserved by CMake")
    namespace = spec.namespace.rstrip("/") if spec.namespace != "/" else ""
    if namespace and (
        not _NAMESPACE.fullmatch(namespace) or namespace != spec.namespace
    ):
        raise PatchSafetyError(
            "Use an absolute ROS namespace such as /robot or the root namespace"
        )
    if type(spec.period_ms) is not int or not 1 <= spec.period_ms <= 86_400_000:
        raise PatchSafetyError(
            "The heartbeat period must be an integer in [1, 86400000] ms"
        )
    for details in (spec.description, spec.maintainer, spec.maintainer_email):
        if (
            not details.strip()
            or len(details) > 160
            or any(ord(ch) < 32 for ch in details)
        ):
            raise PatchSafetyError(
                "Scaffold metadata must use nonempty, bounded single-line text"
            )
    if not _EMAIL.fullmatch(spec.maintainer_email):
        raise PatchSafetyError("The maintainer email must be a plain email address")
    selected = spec.directory
    if selected is None and spec.template not in INFRASTRUCTURE_TEMPLATES:
        selected = "src"
    directory = _path(selected) if selected else PurePosixPath()
    return directory / spec.package_name, node, namespace


def render_scaffold(spec: ScaffoldSpec) -> dict[str, bytes]:
    """Render the selected scaffold as relative paths."""
    infrastructure = spec.template in INFRASTRUCTURE_TEMPLATES
    if spec.distro is not None and not infrastructure:
        raise PatchSafetyError("Select a ROS distribution only for infrastructure")
    if spec.test_layout is not None and (
        spec.template not in _TEST_TEMPLATES
        or spec.test_layout not in {"test", "tests"}
    ):
        raise PatchSafetyError(
            "Choose test or tests for a scaffold that generates tests"
        )
    if spec.period_key is not None and (
        spec.template not in PERIOD_TEMPLATES
        or spec.period_key not in _PERIOD_KEYS.values()
    ):
        raise PatchSafetyError(
            "Choose a supported period key for a scaffold with a period"
        )
    if spec.publisher_depth is not None and (
        spec.template not in HEARTBEAT_TEMPLATES
        or type(spec.publisher_depth) is not int
        or not 1 <= spec.publisher_depth <= MAX_PUBLISHER_DEPTH
    ):
        raise PatchSafetyError(
            "Choose a positive queue depth for a heartbeat publisher"
        )
    if spec.source_naming is not None and (
        spec.template not in _SOURCE_TEMPLATES
        or spec.source_naming not in {"snake_case", "camelCase", "PascalCase"}
    ):
        raise PatchSafetyError(
            "Choose a supported naming style for a scaffold with source"
        )
    if spec.heartbeat_text is not None and (
        spec.template not in HEARTBEAT_TEMPLATES
        or re.fullmatch(r"[ -~]{1,64}", spec.heartbeat_text) is None
    ):
        raise PatchSafetyError(
            "Heartbeat text requires a node template and 1 to 64 printable ASCII characters"
        )
    if spec.heartbeat_cycle_length is not None and (
        spec.template not in HEARTBEAT_TEMPLATES
        or type(spec.heartbeat_cycle_length) is not int
        or not 1 <= spec.heartbeat_cycle_length <= MAX_HEARTBEAT_CYCLE_LENGTH
    ):
        raise PatchSafetyError(
            f"Choose a heartbeat cycle length from 1 to {MAX_HEARTBEAT_CYCLE_LENGTH} for a node template"
        )
    if infrastructure and (
        spec.node_name is not None or spec.namespace or spec.period_ms != 1000
    ):
        raise PatchSafetyError("Infrastructure does not accept node settings")
    service = spec.template in _SERVICE_TEMPLATES
    action = spec.template in _ACTION_TEMPLATES
    has_language = service or action
    if spec.language is not None and (
        not has_language or spec.language not in {"python", "cpp"}
    ):
        raise PatchSafetyError(
            "Choose python or cpp only for a service or action scaffold"
        )
    python_package = spec.template in _PYTHON_PACKAGES or (
        has_language and spec.language != "cpp"
    )
    cpp_package = spec.template in _CPP_PACKAGES or (
        has_language and spec.language == "cpp"
    )
    package, node, namespace = _validate(
        spec, python_package=python_package, cpp_package=cpp_package
    )
    engine = Environment(
        loader=PackageLoader("lens_workspace", "authoring_templates"),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    engine.filters["python_string"] = repr
    engine.filters["cpp_string"] = json.dumps
    if infrastructure:
        files, settings = infrastructure_templates(spec.template, spec.distro)
        return {
            (package.parent / filename).as_posix(): engine.get_template(template)
            .render(package=spec.package_name, **settings)
            .encode()
            for filename, template in sorted(files.items())
        }
    lifecycle = spec.template in {"lifecycle_py", "lifecycle_cpp"}
    composable = spec.template == "composable_cpp"
    source_template = "action" if action else "service" if service else "node"
    interface_packages = {
        "action": "example_interfaces",
        "service": "std_srvs",
        "node": "std_msgs",
    }
    build_type = "ament_python" if python_package else "ament_cmake"
    description = spec.description
    if spec.template == "interfaces_pkg" and description == _DEFAULT_DESCRIPTION:
        description = "ROS 2 interfaces for resource readiness observations."
    test_layout = spec.test_layout or "test"
    words = [part for part in node.split("_") if part]
    source = node
    if spec.source_naming == "camelCase":
        source = words[0] + "".join(part.capitalize() for part in words[1:])
    elif spec.source_naming == "PascalCase":
        source = "".join(part.capitalize() for part in words)
    values = {
        "package": spec.package_name,
        "node": node,
        "node_class": "".join(part.capitalize() for part in words) + "Node",
        "source": source,
        "namespace": namespace,
        "fqn": f"{namespace}/{node}",
        "period_ms": spec.period_ms,
        "period_key": spec.period_key or "period_ms",
        "publisher_depth": spec.publisher_depth or 10,
        "heartbeat_text": spec.heartbeat_text or "ready",
        "heartbeat_cycle_length": spec.heartbeat_cycle_length,
        "description": description,
        "maintainer": spec.maintainer,
        "maintainer_email": spec.maintainer_email,
        "build_type": build_type,
        "test_layout": test_layout,
        "with_params": (python_package or cpp_package)
        and spec.template not in {"service_server", "action_server"},
        "lifecycle": lifecycle,
        "composable": composable,
        "service": service,
        "service_client": spec.template == "service_client",
        "action": action,
        "action_client": spec.template == "action_client",
        "interface_package": interface_packages[source_template],
    }
    launch_path = f"launch/{node}.launch.py"
    params_path = f"config/{node}.yaml"
    templates: dict[str, str | None]
    if python_package:
        templates = {
            "package.xml": "package.xml.j2",
            "setup.py": "setup.py.j2",
            "setup.cfg": "setup.cfg.j2",
            f"resource/{spec.package_name}": None,
            f"{spec.package_name}/__init__.py": "init.py.j2",
            f"{spec.package_name}/{source}.py": f"{source_template}.py.j2",
            launch_path: "launch.py.j2",
            f"{test_layout}/test_node.py": "test_node.py.j2",
        }
    elif cpp_package:
        templates = {
            "package.xml": "package.xml.j2",
            "CMakeLists.txt": "CMakeLists.txt.j2",
            f"src/{source}.cpp": f"{source_template}.cpp.j2",
            launch_path: "composition.launch.py.j2" if composable else "launch.py.j2",
            f"{test_layout}/install_layout.cmake": "install_layout.cmake.j2",
        }
    elif spec.template == "interfaces_pkg":
        templates = {
            "package.xml": "interfaces.package.xml.j2",
            "CMakeLists.txt": "interfaces.CMakeLists.txt.j2",
            "msg/StatusSample.msg": "StatusSample.msg.j2",
            "srv/GetStatus.srv": "GetStatus.srv.j2",
            "action/CollectStatus.action": "CollectStatus.action.j2",
            f"{test_layout}/verify_interfaces.cmake": "verify_interfaces.cmake.j2",
        }
    elif spec.template == "launch_py":
        templates = {launch_path: "launch.py.j2"}
    elif spec.template == "params_yaml":
        templates = {params_path: "params.yaml.j2"}
    elif spec.template == "launch_test":
        templates = {f"{test_layout}/test_{node}_launch.py": "launch_test.py.j2"}
    else:
        raise PatchSafetyError(f"Unknown scaffold template: {spec.template!r}")
    if values["with_params"]:
        templates[params_path] = "params.yaml.j2"
    return {
        (package / filename).as_posix(): engine.get_template(template)
        .render(**values)
        .encode()
        if template is not None
        else b""
        for filename, template in sorted(templates.items())
    }
