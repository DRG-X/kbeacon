"""Command-line interface for scenario reports and regression gates."""

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast

from lens_core.rules import Rule
from lens_core.rules.rule_files import load_custom_rules
from pydantic import ValidationError

from lens_ci.capture import report_from_snapshots
from lens_ci.compare import compare_reports
from lens_ci.digest import DigestProvider, summarize
from lens_ci.models import RunCapture, RunReport, Thresholds
from lens_ci.pipeline import PipelineCapture, analyze_pipeline
from lens_ci.reporters import junit, markdown, sarif
from lens_ci.scenario import ScenarioSpec, run_container_scenarios
from lens_ci.trace import DEFAULT_TRACE_EVENTS, import_trace


def _write(path: Path, content: str) -> None:
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _report(path: Path) -> RunReport:
    return RunReport.model_validate_json(path.read_bytes())


def _launch_nodes(workspace: Path, launch_file: Path) -> list[str]:
    try:
        from lens_workspace import scan_workspace
        from lens_workspace.launch_graph import extract_launch_graph
    except ImportError as exc:
        raise ValueError("Install the workspace package to use --launch-file") from exc
    root = workspace.resolve(strict=True)
    target = (root / launch_file).resolve(strict=True)
    if not target.is_relative_to(root):
        raise ValueError("Select a launch file inside the mounted workspace")
    relative = target.relative_to(root).as_posix()
    graph = extract_launch_graph(scan_workspace(root))
    if any(issue.path == relative for issue in graph.issues):
        raise ValueError(
            "The launch file needs dynamic evaluation. Use --expected-node."
        )
    nodes = [
        node for node in graph.nodes if node.path == relative and not node.conditional
    ]
    if not nodes or any(node.fqn is None for node in nodes):
        raise ValueError(
            "The launch file needs explicit node identities. Use --expected-node."
        )
    return sorted({node.fqn for node in nodes if node.fqn is not None})


def _run(args: argparse.Namespace) -> int:
    argv = args.scenario_argv
    command = argv[1:] if argv[:1] == ["--"] else argv
    if args.scenario is not None or args.image:
        scenario = _scenario(args, command)
        expected = set(scenario.expected_nodes)
        if scenario.launch_file is not None:
            expected.update(_launch_nodes(scenario.workspace, scenario.launch_file))
        report = run_container_scenarios(
            scenario.image,
            scenario.workspace,
            scenario.argv,
            expected_nodes=sorted(expected),
            duration=scenario.duration,
            readiness_timeout=scenario.readiness_timeout,
            repetitions=scenario.repetitions,
            container_user=scenario.container_user,
            extra_rules=load_custom_rules(scenario.rule_files),
        )
    else:
        if not args.capture or command:
            raise ValueError(
                "provide --capture or select --image followed by a scenario command"
            )
        if args.launch_file is not None:
            raise ValueError("--launch-file requires --image")
        report = _captured_report(
            args.capture, load_custom_rules(args.rule_files or [])
        )
    _write(args.output, report.model_dump_json(indent=2) + "\n")
    return 0


def _scenario(args: argparse.Namespace, command: Sequence[str]) -> ScenarioSpec:
    options = {
        name: value
        for name in ScenarioSpec.model_fields
        if (value := getattr(args, name, None)) is not None
    }
    if args.scenario is not None:
        if args.capture or command or options:
            raise ValueError("select either --scenario or individual capture options")
        return ScenarioSpec.model_validate_json(args.scenario.read_bytes())
    if args.capture:
        raise ValueError("select either capture files or a scenario command")
    return ScenarioSpec.model_validate({**options, "argv": command})


def _captured_report(paths: Sequence[Path], rules: tuple[Rule, ...]) -> RunReport:
    runs = []
    for path in paths:
        capture = RunCapture.model_validate_json(path.read_bytes())
        runs.append(
            report_from_snapshots(
                capture.run_id,
                capture.snapshots,
                findings=capture.findings
                if "findings" in capture.model_fields_set
                else None,
                health_score=capture.health_score,
                pipelines=capture.pipelines,
                extra_rules=rules,
            )
        )
    return RunReport(runs=runs)


def _baseline(args: argparse.Namespace) -> int:
    _write(args.output, _report(args.report).model_dump_json(indent=2) + "\n")
    return 0


def _compare(args: argparse.Namespace) -> int:
    thresholds = (
        Thresholds.model_validate_json(args.thresholds.read_bytes())
        if args.thresholds
        else None
    )
    comparison = compare_reports(
        _report(args.baseline), _report(args.report), thresholds
    )
    digest: tuple[str, ...] = ()
    if args.ai:
        if args.digest_provider is None:
            print("lens ci: configure a provider for the AI summary", file=sys.stderr)
        else:
            try:
                digest = summarize(
                    comparison,
                    args.digest_provider,
                    budget_microusd=args.digest_budget_microusd,
                )
            except Exception as error:
                print(
                    f"lens ci: AI summary unavailable ({type(error).__name__})",
                    file=sys.stderr,
                )
    human_result = markdown(comparison, digest=digest)
    if args.sarif:
        _write(args.sarif, sarif(comparison, args.report.name))
    if args.junit:
        _write(args.junit, junit(comparison))
    if args.markdown:
        _write(args.markdown, human_result)
    if getattr(args, "json", False):
        print(comparison.model_dump_json(indent=2))
    else:
        print(human_result, end="")
    return 0 if comparison.passed else 1


def _pipeline(args: argparse.Namespace) -> int:
    with args.capture.open("rb") as stream:
        maximum = 32 * 1024 * 1024
        content = stream.read(maximum + 1)
    if len(content) > maximum:
        raise ValueError("pipeline capture exceeds 32 MiB")
    capture = PipelineCapture.model_validate_json(content)
    report = analyze_pipeline(capture.spec, capture.events)
    document = report.model_dump_json(indent=2)
    if args.output:
        _write(args.output, document + "\n")
    else:
        print(document)
    return int(args.fail_on_budget and report.budget_alert is not None)


def _trace(args: argparse.Namespace) -> int:
    report = import_trace(args.directory, args.maximum_events).model_dump_json(indent=2)
    if args.output:
        _write(args.output, report + "\n")
    else:
        print(report)
    return 0


def execute(args: argparse.Namespace) -> int:
    operation = cast(Callable[[argparse.Namespace], int], args.ci_operation)
    try:
        return operation(args)
    except ValidationError as error:
        print(
            f"lens ci: invalid input ({error.error_count()} validation errors)",
            file=sys.stderr,
        )
        for detail in error.errors(
            include_url=False, include_context=False, include_input=False
        )[:5]:
            field = ".".join(str(part) for part in detail["loc"])
            print(f"  {field or 'document'} ({detail['type']})", file=sys.stderr)
        return 4
    except (OSError, ValueError) as error:
        print(f"lens ci: {error}", file=sys.stderr)
        return 4


def register(
    parser: argparse.ArgumentParser,
    *,
    digest_provider: DigestProvider | None = None,
    digest_budget_microusd: int = 0,
    reviewed_provider: bool = False,
) -> None:
    """Register CI subcommands on the argument parser for `lens ci`."""

    subcommands = parser.add_subparsers(dest="ci_command", required=True)

    run = subcommands.add_parser(
        "run", help="Run a Docker scenario or analyze recorded evidence"
    )
    run.add_argument(
        "--capture",
        type=Path,
        action="append",
        help="Evidence for one run",
    )
    run.add_argument(
        "--scenario",
        type=Path,
        help="JSON file with the local image, driver argv and scenario options",
    )
    run.add_argument(
        "--image",
        help="Local Docker image containing a snapshot-emitting scenario driver",
    )
    run.add_argument("--workspace", type=Path)
    run.add_argument(
        "--container-user", help="Docker user or UID:GID (defaults to the invoking IDs)"
    )
    run.add_argument("--expected-node", dest="expected_nodes", action="append")
    run.add_argument(
        "--launch-file",
        type=Path,
        help="derive required node identities from a literal Python, XML or YAML launch inside the workspace",
    )
    run.add_argument("--duration", type=float, help="measurement window (default: 60s)")
    run.add_argument(
        "--readiness-timeout", type=float, help="readiness limit (default: 30s)"
    )
    run.add_argument("--repetitions", type=int, help="isolated runs (default: 3)")
    run.add_argument(
        "--rule-file",
        dest="rule_files",
        type=Path,
        action="append",
        help="evaluate a local YAML threshold rule against each scenario snapshot",
    )
    run.add_argument("--output", type=Path, default=Path("report.json"))
    run.add_argument(
        "scenario_argv", nargs=argparse.REMAINDER, help="Scenario driver argv after --"
    )
    run.set_defaults(handler=execute, ci_operation=_run)

    baseline = subcommands.add_parser(
        "baseline", help="Save a verified report as a baseline"
    )
    baseline.add_argument("report", type=Path)
    baseline.add_argument("--output", type=Path, default=Path("baseline.json"))
    baseline.set_defaults(handler=execute, ci_operation=_baseline)

    compare = subcommands.add_parser(
        "compare", help="Compare a report against a baseline"
    )
    compare.add_argument("baseline", type=Path)
    compare.add_argument("report", type=Path)
    compare.add_argument(
        "--thresholds", type=Path, help="JSON thresholds to override the defaults"
    )
    compare.add_argument("--sarif", type=Path)
    compare.add_argument("--junit", type=Path)
    compare.add_argument("--markdown", type=Path)
    compare.add_argument(
        "--ai",
        action="store_true",
        help="rank report evidence with a configured provider",
    )
    if reviewed_provider:
        compare.add_argument(
            "--anthropic-config", type=Path, help="use a reviewed Anthropic summary"
        )
        compare.add_argument(
            "--provider-cap-microusd", type=int, help="authorized spend for this run"
        )
        compare.add_argument(
            "--provider-audit", type=Path, help="new private provider audit file"
        )
    compare.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print JSON to standard output",
    )
    compare.set_defaults(
        handler=execute,
        ci_operation=_compare,
        digest_provider=digest_provider,
        digest_budget_microusd=digest_budget_microusd,
    )

    pipeline = subcommands.add_parser(
        "pipeline", help="Analyze explicitly correlated stage events"
    )
    pipeline.add_argument("capture", type=Path)
    pipeline.add_argument("--output", type=Path)
    pipeline.add_argument(
        "--fail-on-budget",
        action="store_true",
        help="return exit code 1 for a confirmed budget overrun",
    )
    pipeline.set_defaults(handler=execute, ci_operation=_pipeline)

    trace = subcommands.add_parser(
        "trace", help="Import a local ROS 2 CTF trace (Linux)"
    )
    trace.add_argument(
        "directory", type=Path, help="CTF trace or LTTng session directory"
    )
    trace.add_argument("--maximum-events", type=int, default=DEFAULT_TRACE_EVENTS)
    trace.add_argument("--output", type=Path)
    trace.set_defaults(handler=execute, ci_operation=_trace)


def main(
    argv: Sequence[str] | None = None,
    *,
    digest_provider: DigestProvider | None = None,
    digest_budget_microusd: int = 0,
) -> int:
    parser = argparse.ArgumentParser(prog="lens ci")
    register(
        parser,
        digest_provider=digest_provider,
        digest_budget_microusd=digest_budget_microusd,
    )
    args = parser.parse_args(argv)
    return execute(args)
