"""Run an explicit scenario driver in a contained local Docker image."""

import csv
import io
import os
import selectors
import subprocess
import time
from collections.abc import Sequence
from math import isfinite
from pathlib import Path
from uuid import uuid4

from lens_core.models import Contract, Finding, Latency, Snapshot
from lens_core.rules import Rule, evaluate_snapshot
from pydantic import ConfigDict, Field, TypeAdapter

from lens_ci.capture import report_from_snapshots
from lens_ci.models import RunReport, ScenarioRun

MAX_SAMPLE_BYTES = 8 * 1024 * 1024
MAX_CAPTURE_BYTES = 128 * 1024 * 1024


class ScenarioSpec(Contract):
    """A reusable input for the isolated scenario runner."""

    model_config = ConfigDict(extra="forbid")

    image: str = Field(min_length=1)
    argv: list[str] = Field(min_length=1)
    workspace: Path = Path(".")
    expected_nodes: list[str] = Field(default_factory=list)
    launch_file: Path | None = None
    duration: float = Field(default=60, gt=0)
    readiness_timeout: float = Field(default=30, gt=0)
    repetitions: int = Field(default=3, ge=1)
    container_user: str | None = None
    rule_files: list[Path] = Field(default_factory=list)


class ScenarioSample(Contract):
    snapshot: Snapshot
    findings: list[Finding] = Field(default_factory=list)
    health_score: float | None = Field(default=None, ge=0, le=100)
    pipelines: dict[str, Latency] = Field(default_factory=dict)


SAMPLE_FORMAT: TypeAdapter[ScenarioSample | Snapshot] = TypeAdapter(
    ScenarioSample | Snapshot
)


def _create_args(
    name: str,
    image: str,
    workspace: Path,
    command: Sequence[str],
    user: str | None = None,
    *,
    run_id: str | None = None,
) -> list[str]:
    mount = io.StringIO()
    csv.writer(mount, lineterminator="").writerow(
        [
            "type=bind",
            f"source={workspace}",
            "target=/workspace",
            "readonly",
        ]
    )
    return [
        "docker",
        "create",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--init",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=128",
        "--memory=2g",
        "--cpus=2",
        "--log-driver=none",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=512m",
        "--mount",
        mount.getvalue(),
        "--workdir=/workspace",
        f"--user={user or f'{os.getuid()}:{os.getgid()}'}",
        "--env=HOME=/tmp",
        "--env=ROS_LOG_DIR=/tmp/ros-log",
        "--env=PYTHONUNBUFFERED=1",
        *([f"--env=ROSLENS_CI_RUN_ID={run_id}"] if run_id is not None else []),
        "--",
        image,
        *command,
    ]


def _read_scenario(
    name: str,
    run_id: str,
    expected_nodes: set[str],
    duration: float,
    readiness_timeout: float,
    extra_rules: tuple[Rule, ...],
) -> ScenarioRun:
    snapshots: list[Snapshot] = []
    findings: dict[str, Finding] = {}
    pipelines: dict[str, Latency] = {}
    health_score = None
    missing = expected_nodes
    ready = False
    deadline = time.monotonic() + readiness_timeout
    bytes_read = 0
    pending = b""
    with (
        subprocess.Popen(
            ["docker", "start", "--attach", name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as process,
        selectors.DefaultSelector() as selector,
    ):
        assert process.stdout is not None
        selector.register(process.stdout, selectors.EVENT_READ)
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                if not selector.select(remaining):
                    break
                data = os.read(process.stdout.fileno(), 65536)
                if not data:
                    try:
                        status = f" (exit {process.wait(timeout=1)})"
                    except subprocess.TimeoutExpired:
                        status = " (snapshot stream closed)"
                    raise ValueError(
                        f"scenario driver exited before completing {run_id}{status}"
                    )
                bytes_read += len(data)
                if bytes_read > MAX_CAPTURE_BYTES:
                    raise ValueError(
                        f"scenario evidence exceeds {MAX_CAPTURE_BYTES} bytes for {run_id}"
                    )
                *lines, pending = (pending + data).split(b"\n")
                if len(pending) > MAX_SAMPLE_BYTES:
                    raise ValueError(
                        f"scenario sample exceeds {MAX_SAMPLE_BYTES} bytes for {run_id}"
                    )

                for line in lines:
                    if ready and time.monotonic() >= deadline:
                        break
                    if not line.strip():
                        continue
                    if len(line) > MAX_SAMPLE_BYTES:
                        raise ValueError(
                            f"scenario sample exceeds {MAX_SAMPLE_BYTES} bytes for {run_id}"
                        )
                    sample = SAMPLE_FORMAT.validate_json(line)
                    if isinstance(sample, Snapshot):
                        sample = ScenarioSample(snapshot=sample)
                    if not ready:
                        missing = expected_nodes - {
                            node.fqn for node in sample.snapshot.nodes
                        }
                        if missing:
                            continue
                        ready = True
                        deadline = time.monotonic() + duration
                    snapshots.append(sample.snapshot)
                    observed_findings = (
                        sample.findings
                        if "findings" in sample.model_fields_set
                        else evaluate_snapshot(sample.snapshot)
                    )
                    for finding in observed_findings:
                        previous = findings.get(finding.id)
                        if previous is None or finding.last_seen >= previous.last_seen:
                            findings[finding.id] = finding
                    pipelines.update(sample.pipelines)
                    if sample.health_score is not None:
                        health_score = sample.health_score
        finally:
            process.kill()

    if not ready:
        detail = (
            f"expected nodes missing: {', '.join(sorted(missing))}"
            if missing
            else "no snapshots received"
        )
        raise ValueError(f"scenario readiness timed out for {run_id} ({detail})")
    return report_from_snapshots(
        run_id,
        snapshots,
        findings=findings.values(),
        health_score=health_score,
        pipelines=pipelines,
        extra_rules=extra_rules,
    )


def run_container_scenarios(
    image: str,
    workspace: Path,
    command: Sequence[str],
    *,
    expected_nodes: Sequence[str] = (),
    duration: float = 60,
    readiness_timeout: float = 30,
    repetitions: int = 3,
    container_user: str | None = None,
    extra_rules: tuple[Rule, ...] = (),
) -> RunReport:
    """Consume one snapshot stream per isolated attempt, beginning after readiness."""

    if not command or not command[0] or not image:
        raise ValueError("a Docker image and an explicit scenario command are required")
    if repetitions < 1:
        raise ValueError("repetitions must be at least 1")
    if any(
        not isfinite(value) or value <= 0 for value in (duration, readiness_timeout)
    ):
        raise ValueError("duration and readiness timeout must be finite and positive")
    workspace = workspace.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("the mounted workspace must be a directory")

    runs = []
    for index in range(1, repetitions + 1):
        name = f"roslens-ci-{uuid4().hex}"
        run_id = f"run-{index}"
        created = False
        try:
            creation = subprocess.run(
                _create_args(
                    name, image, workspace, command, container_user, run_id=run_id
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=180,
                check=False,
            )
            if creation.returncode != 0:
                detail = creation.stderr.decode(errors="replace").strip()
                raise ValueError(f"cannot create scenario container: {detail}")
            created = True
            runs.append(
                _read_scenario(
                    name,
                    run_id,
                    set(expected_nodes),
                    duration,
                    readiness_timeout,
                    extra_rules,
                )
            )
        except subprocess.TimeoutExpired:
            raise ValueError(
                f"Docker timed out creating scenario container {name}"
            ) from None
        finally:
            try:
                removal = subprocess.run(
                    ["docker", "rm", "--force", name],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise ValueError(
                    f"Docker timed out removing scenario container {name}"
                ) from None
            if created and removal.returncode != 0:
                raise ValueError(f"Docker could not remove scenario container {name}")
    return RunReport(runs=runs)
