"""Check workspace keys using the operator's installed, cached rosdep."""

import os
import re
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from time import monotonic
from typing import Literal
from xml.parsers import expat

from ._paths import read_workspace_file
from .diagnostics import (
    WorkspaceDiagnostic,
    WorkspaceDiagnosticIssue,
    WorkspaceDiagnostics,
)
from .scanner import (
    MAX_MANIFEST_BYTES,
    PACKAGE_NAME,
    WorkspaceScan,
    _manifest_anchors,
    _parse_manifest,
)

ROSDEP_UBUNTU = {"humble": "jammy", "jazzy": "noble", "lyrical": "resolute"}
_ANCHORS = ("rclcpp", "cmake")
_BATCH_SIZE = 128
_TIMEOUT = 20.0
_MARKER = re.compile(r"#ROSDEP\[([a-zA-Z0-9_-]+)\]")
_INSTALLER = re.compile(r"#[a-zA-Z0-9_-]+")
_ABSENT = re.compile(r"ERROR: no rosdep rule for '([a-zA-Z0-9_-]+)'")
_Unavailable = Literal["missing", "platform"]


def _parse_resolution(
    response: subprocess.CompletedProcess[str], keys: tuple[str, ...], distro: str
) -> tuple[set[str], str | None]:
    """Accept completed key-by-key output or a specific platform failure."""
    records: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in response.stdout.splitlines():
        if match := _MARKER.fullmatch(line):
            key = match[1]
            if len(records) == len(keys) or key != keys[len(records)]:
                raise ValueError("Unexpected rosdep key in the resolution response")
            current = records.setdefault(key, [])
        elif current is not None:
            current.append(line)
        else:
            raise ValueError("Unexpected rosdep resolution response")

    if records.get("rclcpp") != ["#apt", f"ros-{distro}-rclcpp"] or records.get(
        "cmake"
    ) != ["#apt", "cmake"]:
        raise ValueError("The cached distro and Ubuntu rules could not be confirmed")

    failures = response.stderr.strip().splitlines()
    absent = {match[1] for line in failures if (match := _ABSENT.fullmatch(line))}
    if (
        tuple(records) == keys
        and len(failures) == len(absent)
        and response.returncode == (1 if absent else 0)
        and absent == {key for key, payload in records.items() if not payload}
        and all(
            not payload or (len(payload) == 2 and _INSTALLER.fullmatch(payload[0]))
            for payload in records.values()
        )
    ):
        return absent, None

    # A platform ResolutionError interrupts the batch at its final key. rosdep
    # reports accumulated unknown keys only on normal completion, so rerun those.
    last_key = next(reversed(records))
    quoted_key = re.escape(last_key)
    platform_error = re.compile(
        rf"ERROR: (?:No definition of \[{quoted_key}\] for OS(?: version)? "
        r"\[[a-zA-Z0-9._-]+\]|"
        rf'\[{quoted_key}\] defined as "not available" for OS version '
        r"\[[a-zA-Z0-9._-]+\])"
    )
    if (
        response.returncode == 1
        and last_key not in _ANCHORS
        and not records[last_key]
        and failures
        and platform_error.fullmatch(failures[0])
        and not any(line.startswith(("ERROR:", "WARNING:")) for line in failures[1:])
    ):
        return set(), last_key
    raise ValueError("rosdep did not return a complete cache lookup")


def _lookup(
    keys: Iterable[str], distro: str, root: Path
) -> tuple[dict[str, _Unavailable], str | None]:
    resolved: dict[str, _Unavailable] = {}
    try:
        path = os.pathsep.join(
            str(directory)
            for token in os.get_exec_path()
            if (directory := Path(token)).is_absolute()
            and not directory.resolve().is_relative_to(root)
        )
        executable = shutil.which("rosdep", path=path) if path else None
        if executable is None or Path(executable).resolve().is_relative_to(root):
            return resolved, "An installed rosdep executable could not be located"
        home = Path.home()
        ros_home = Path(os.environ.get("ROS_HOME", home / ".ros")).expanduser()
        if not ros_home.is_absolute() or ros_home.resolve().is_relative_to(root):
            return resolved, "The rosdep cache must be outside the scanned workspace"
        cache = (ros_home / "rosdep" / "sources.cache").resolve()
        if cache.is_relative_to(root) or (
            cache.is_dir()
            and any(
                file.is_symlink() and file.resolve().is_relative_to(root)
                for file in cache.iterdir()
            )
        ):
            return resolved, "The rosdep cache must be outside the scanned workspace"
        env = {
            "HOME": str(home),
            "PATH": path,
            "LC_ALL": "C.UTF-8",
            "ROS_HOME": str(ros_home),
            "ROS_VERSION": "2",
            "ROS_PYTHON_VERSION": "3",
            "ROS_DISTRO": distro,
        }
        command = [
            executable,
            "--sources-cache-dir",
            str(cache),
            f"--rosdistro={distro}",
            f"--os=ubuntu:{ROSDEP_UBUNTU[distro]}",
            "resolve",
        ]
        candidates = sorted(set(keys).difference(_ANCHORS))
        deadline = monotonic() + _TIMEOUT
        for start in range(0, max(1, len(candidates)), _BATCH_SIZE):
            batch = candidates[start : start + _BATCH_SIZE]
            platform_misses: list[str] = []
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return resolved, "The local rosdep lookup exceeded its time limit"
                requested = (*_ANCHORS, *batch)
                response = subprocess.run(
                    [*command, *requested],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=remaining,
                    stdin=subprocess.DEVNULL,
                    cwd="/",
                    env=env,
                    check=False,
                )
                absent, platform = _parse_resolution(response, requested, distro)
                if platform is None:
                    resolved.update(dict.fromkeys(absent, "missing"))
                    resolved.update(dict.fromkeys(platform_misses, "platform"))
                    break
                platform_misses.append(platform)
                batch.remove(platform)
    except subprocess.TimeoutExpired:
        return resolved, "The local rosdep lookup exceeded its time limit"
    except (OSError, RuntimeError):
        return resolved, "The installed rosdep or its cached sources could not be read"
    except ValueError as error:
        return resolved, str(error)
    return resolved, None


def diagnose_rosdep(workspace: WorkspaceScan, distro: str) -> WorkspaceDiagnostics:
    """Report only confirmed misses against cached rules for the target platform."""
    if distro not in ROSDEP_UBUNTU:
        raise ValueError("Select a supported ROS distro for the rosdep check")
    local = {package.name for package in workspace.packages}
    prefixes = (
        tuple(
            prefix / "share/ament_index/resource_index/packages"
            for value in os.environ.get("AMENT_PREFIX_PATH", "").split(os.pathsep)
            if (prefix := Path(value)).is_absolute()
        )
        if os.environ.get("ROS_DISTRO") == distro
        else ()
    )
    wanted = {
        package.manifest_path: {
            (dependency.tag, dependency.name)
            for dependency in package.dependencies
            if dependency.condition is None
            and len(dependency.name) <= 128
            and PACKAGE_NAME.fullmatch(dependency.name)
            and dependency.name not in local
            and not any(os.path.isfile(prefix / dependency.name) for prefix in prefixes)
        }
        for package in workspace.packages
    }
    keys = {name for declarations in wanted.values() for _, name in declarations}
    if not keys:
        return WorkspaceDiagnostics((), ())

    failures, issue = _lookup(keys, distro, workspace.root)
    issues = (
        [WorkspaceDiagnosticIssue(".", "rosdep_unavailable", issue)] if issue else []
    )
    diagnostics: list[WorkspaceDiagnostic] = []
    for package in workspace.packages:
        path = package.manifest_path
        misses = {item for item in wanted[path] if item[1] in failures}
        if not misses:
            continue
        try:
            content = read_workspace_file(workspace.root, path, MAX_MANIFEST_BYTES)
            if _parse_manifest(content, package.path, path) != package:
                raise ValueError("Manifest changed during rosdep resolution")
            anchors = _manifest_anchors(content, misses)
        except (OSError, ValueError, SyntaxError, expat.ExpatError):
            issues.append(
                WorkspaceDiagnosticIssue(
                    path, "read_error", "Could not verify the current manifest anchor"
                )
            )
            continue
        for key, line, column in anchors:
            detail = (
                "is absent from the selected rosdep cache"
                if failures[key] == "missing"
                else "has no rosdep mapping for the selected Ubuntu release"
            )
            diagnostics.append(
                WorkspaceDiagnostic(
                    "DEP-005",
                    f"{key!r} {detail} ({distro}, Ubuntu {ROSDEP_UBUNTU[distro]}).",
                    path,
                    line,
                    column,
                    path,
                )
            )
    return WorkspaceDiagnostics(tuple(diagnostics), tuple(issues))
