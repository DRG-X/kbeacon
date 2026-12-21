"""Command-line adapters for local workspace and bag analysis."""

import argparse
import json
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from lens_cli.connection import load_snapshot

if TYPE_CHECKING:
    from lens_workspace.authoring import PatchPreview


def _json_default(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _print_json(value) -> None:
    print(json.dumps(value, default=_json_default, indent=2, ensure_ascii=True))


def offline_doctor(args: argparse.Namespace) -> int:
    from lens_core.models import CodeRef, Finding

    from lens_cli.output import finding_document, findings_exceed

    if args.rule_file or args.ignore_file or args.rate_baseline:
        raise ValueError(
            "Live-graph rule files, suppressions and baselines require --snapshot or --live"
        )
    format = "json" if args.json else args.format
    details: list[str] = []
    if args.bag is not None:
        try:
            from lens_bags import BagError, index_bag
        except ImportError as exc:
            raise ValueError(
                "Install the private bag-analysis package to use --bag"
            ) from exc
        try:
            bag = index_bag(args.bag, args.bag_cache or Path(".lens/bags"))
            findings = bag.findings()
        except BagError as exc:
            raise ValueError(str(exc)) from exc
        source = bag.bag_id
        heading = f"RosLens recording diagnosis · {args.bag.name}"
    else:
        if args.bag_cache is not None:
            raise ValueError("Use --bag-cache with lens doctor --bag")
        try:
            from lens_workspace import diagnose_workspace, scan_workspace
        except ImportError as exc:
            raise ValueError(
                "Install the private workspace-analysis package to use --workspace"
            ) from exc
        workspace = scan_workspace(args.workspace)
        report = diagnose_workspace(workspace)
        source = f"workspace:{workspace.root.name}"
        heading = f"RosLens workspace diagnosis · {workspace.root.name}"
        now = datetime.now(timezone.utc)
        findings = [
            Finding(
                id=sha256(
                    f"{item.code}:{item.path}:{item.line}:{item.col}:{item.detail}".encode()
                ).hexdigest(),
                rule_id=item.code,
                category="concurrency" if item.code.startswith("CONC-") else "config",
                severity=item.severity,
                title=f"{item.code} in {item.path}",
                summary=f"{item.path}:{item.line}:{item.col} {item.detail}",
                entities=[],
                evidence=[],
                code_refs=[
                    CodeRef(
                        file=item.path,
                        line=item.line,
                        col=item.col,
                        snippet="",
                        confidence=1,
                    )
                ],
                confidence=1,
                first_seen=now,
                last_seen=now,
                source_id=source,
            )
            for item in report.diagnostics
        ]
        details = [
            f"{issue.path}: {issue.detail}"
            for issue in (*workspace.issues, *report.issues)
        ]
    if format == "json":
        _print_json({"source_id": source, "findings": findings, "issues": details})
    else:
        print(finding_document(findings, heading, format, details=details))
    return int(findings_exceed(findings, args.fail_on))


def offline_ask(args: argparse.Namespace) -> int:
    try:
        from lens_bags import BagError, answer_bag_question, index_bag
    except ImportError as exc:
        raise ValueError(
            "Install the private bag-analysis package to use --bag"
        ) from exc
    try:
        bag = index_bag(args.bag, args.bag_cache or Path(".lens/bags"))
        answer = answer_bag_question(bag, args.question)
    except BagError as exc:
        raise ValueError(str(exc)) from exc
    if args.json:
        _print_json(answer)
    else:
        print(answer.answer)
        for unknown in answer.unknowns:
            print(unknown)
    return 0


def register_bag(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    for action in (
        "summary",
        "timeline",
        "series",
        "analyze",
        "report",
        "diff",
        "slice",
        "replay",
        "ask",
    ):
        command = actions.add_parser(action)
        command.add_argument("path", type=Path)
        command.add_argument("--cache", type=Path, default=Path(".lens/bags"))
        command.add_argument("--ros-distro")
        command.add_argument("--workspace", type=Path)
        if action == "timeline":
            command.add_argument("topic")
            command.add_argument("--bins", type=int, default=600)
        if action == "series":
            command.add_argument("field")
            command.add_argument("--points", type=int, default=2000)
        if action in {"timeline", "series", "slice", "diff", "replay"}:
            command.add_argument("--start-ns", type=int)
            command.add_argument("--end-ns", type=int)
        if action == "diff":
            command.add_argument("candidate", type=Path)
            command.add_argument("--baseline-anchor-ns", type=int)
            command.add_argument("--candidate-anchor-ns", type=int)
            command.add_argument("--fields", nargs="*", default=[])
        if action == "slice":
            command.add_argument("output", type=Path)
            command.add_argument("--fields", nargs="+", required=True)
            command.add_argument("--format", choices=["csv", "parquet"])
        if action == "replay":
            command.add_argument("--step-ns", type=int, default=1_000_000_000)
            command.add_argument("--topic", action="append")
            command.add_argument(
                "--use-log-time-as-clock",
                action="store_true",
                help="compare recorded header and transform stamps with bag log time",
            )
            command.add_argument(
                "--graph-capture",
                type=Path,
                help="Companion Snapshot JSONL on the bag's UTC log time base",
            )
            command.add_argument(
                "--graph-max-age-ns",
                type=int,
                default=2_000_000_000,
                help="Maximum age of the selected nonfuture companion snapshot",
            )
        if action == "ask":
            command.add_argument(
                "question", help="Question about one recorded topic or field"
            )
            command.add_argument(
                "--anthropic-config",
                type=Path,
                help="opt in to reviewed question interpretation",
            )
            command.add_argument(
                "--provider-cap-microusd",
                type=int,
                help="authorized spend for this run",
            )
            command.add_argument(
                "--provider-audit", type=Path, help="new private provider audit file"
            )
        if action in {"analyze", "report"}:
            command.add_argument(
                "--expect-topic",
                action="append",
                default=[],
                help="Require recorded messages for this topic; repeat for a recording profile",
            )
            command.add_argument(
                "--reference",
                type=Path,
                help="Require each nonempty topic from this known-good recording",
            )
            command.add_argument(
                "--expect-vary",
                action="append",
                default=[],
                metavar="/TOPIC:FIELD",
                help="Check for constant runs in this numeric field; repeat for more fields",
            )
            command.add_argument(
                "--use-sim-time",
                action="store_true",
                help="The recording uses simulated time and must contain /clock",
            )
        if action == "report":
            command.add_argument(
                "--format", choices=["html", "markdown", "pdf"], default="html"
            )
            command.add_argument(
                "--output", type=Path, help="write a PDF to a new file"
            )


def bag_command(args: argparse.Namespace) -> int:
    if args.action == "report" and (args.format == "pdf") != (args.output is not None):
        raise ValueError("Specify --format pdf and --output together")
    try:
        from lens_bags import (
            BagError,
            answer_bag_question,
            compare_bags,
            export_slice,
            index_bag,
            replay_bag,
        )
    except ImportError as exc:
        raise ValueError(
            "Install the private bag-analysis package to use lens bag"
        ) from exc
    try:
        bag = index_bag(
            args.path, args.cache, ros_distro=args.ros_distro, workspace=args.workspace
        )
        if args.action == "replay":
            for frame in replay_bag(
                bag,
                start_ns=args.start_ns,
                end_ns=args.end_ns,
                step_ns=args.step_ns,
                topics=args.topic,
                use_log_time_as_header_clock=args.use_log_time_as_clock,
                graph_capture=args.graph_capture,
                graph_max_age_ns=args.graph_max_age_ns,
            ):
                print(
                    json.dumps(frame, default=_json_default, ensure_ascii=True),
                    flush=True,
                )
            return 0
        if args.action in {"analyze", "report"}:
            expected_topics = set(args.expect_topic)
            if args.reference is not None:
                reference = index_bag(
                    args.reference,
                    args.cache,
                    ros_distro=args.ros_distro,
                    workspace=args.workspace,
                )
                expected_topics.update(
                    topic.name for topic in reference.summary().topics if topic.count
                )
            if args.action == "report" and args.format == "pdf":
                from lens_bags.report_pdf import export_pdf_report

                export_pdf_report(
                    bag,
                    args.output,
                    expected_topics=expected_topics,
                    expected_variation=args.expect_vary,
                    use_sim_time=args.use_sim_time,
                )
            elif args.action == "report":
                print(
                    bag.report(
                        args.format,
                        expected_topics=expected_topics,
                        expected_variation=args.expect_vary,
                        use_sim_time=args.use_sim_time,
                    )
                )
            else:
                _print_json(
                    bag.findings(
                        expected_topics=expected_topics,
                        expected_variation=args.expect_vary,
                        use_sim_time=args.use_sim_time,
                    )
                )
            return 0
        if args.action == "ask":
            if args.anthropic_config is not None:
                from lens_cli.providers import reviewed_bag_answer

                result = reviewed_bag_answer(args, bag)
            else:
                result = answer_bag_question(bag, args.question)
        elif args.action == "diff":
            candidate = index_bag(
                args.candidate,
                args.cache,
                ros_distro=args.ros_distro,
                workspace=args.workspace,
            )
            result = compare_bags(
                bag,
                candidate,
                fields=args.fields,
                baseline_anchor_ns=args.baseline_anchor_ns,
                candidate_anchor_ns=args.candidate_anchor_ns,
                start_ns=args.start_ns,
                end_ns=args.end_ns,
            )
        elif args.action == "slice":
            result = export_slice(
                bag,
                args.output,
                fields=args.fields,
                start_ns=args.start_ns,
                end_ns=args.end_ns,
                format=args.format,
            )
        elif args.action == "timeline":
            result = bag.timeline(
                args.topic,
                start_ns=args.start_ns,
                end_ns=args.end_ns,
                max_bins=args.bins,
            )
        elif args.action == "series":
            result = bag.series(
                args.field,
                start_ns=args.start_ns,
                end_ns=args.end_ns,
                max_points=args.points,
            )
        else:
            result = bag.summary()
    except BagError as exc:
        raise ValueError(str(exc)) from exc
    _print_json(result)
    return 0


def workspace_command(args: argparse.Namespace) -> int:
    if args.anthropic_config is not None and args.action != "fix":
        raise ValueError("Use --anthropic-config with lens workspace fix")
    catalogue = (args.catalogue_from, args.catalogue_to)
    if any(value is not None for value in catalogue) and (
        args.action != "diagnose" or None in catalogue
    ):
        raise ValueError("Specify both --from and --to with lens workspace diagnose")
    if args.rosdep_distro is not None and args.action != "diagnose":
        raise ValueError("Use --rosdep-distro with lens workspace diagnose")
    if (args.log is not None) != (args.action == "build-log"):
        raise ValueError("Specify --log with lens workspace build-log")
    try:
        from lens_workspace import (
            compare_runtime,
            diagnose_workspace,
            extract_code_graph,
            scan_workspace,
        )
    except ImportError as exc:
        raise ValueError(
            "Install the private workspace-analysis package to use lens workspace"
        ) from exc
    scanned = scan_workspace(args.path)
    if args.action == "scan":
        result = scanned
    elif args.action == "launch-graph":
        from lens_workspace.launch_graph import extract_launch_graph

        result = extract_launch_graph(scanned)
    elif args.action == "build-log":
        from lens_workspace.build_log import read_colcon_log

        result = read_colcon_log(scanned, args.log)
    elif args.action == "diagnose":
        from lens_workspace.diagnostics import WorkspaceDiagnostics

        reports = [diagnose_workspace(scanned)]
        if args.rosdep_distro is not None:
            from lens_workspace._rosdep import diagnose_rosdep

            reports.append(diagnose_rosdep(scanned, args.rosdep_distro))
        if args.catalogue_from is not None:
            try:
                from lens_migrate.planner import workspace_deprecations
            except ImportError as exc:
                raise ValueError(
                    "Install the private migration package to check API deprecations"
                ) from exc
            reports.append(
                workspace_deprecations(scanned, args.catalogue_from, args.catalogue_to)
            )
        result = WorkspaceDiagnostics(
            tuple(
                sorted(
                    (item for report in reports for item in report.diagnostics),
                    key=lambda item: (item.path, item.line, item.col, item.code),
                )
            ),
            tuple(issue for report in reports for issue in report.issues),
        )
    elif args.action == "conventions":
        from lens_workspace.conventions import detect_workspace_conventions

        conventions = detect_workspace_conventions(scanned)
        result = {
            **asdict(conventions),
            "scaffold_language": conventions.scaffold_language,
        }
    elif args.action == "fix":
        from lens_workspace.dependency_fix import preview_dependency_fix

        if args.anthropic_config is not None:
            from lens_cli.providers import reviewed_priority

            if args.approve or any(
                (args.diagnostic_code, args.diagnostic_file, args.line, args.column)
            ):
                raise ValueError(
                    "Use the explicit diagnostic location when applying a reviewed fix"
                )
            candidates = [
                item
                for item in diagnose_workspace(scanned).diagnostics
                if item.code in {"DEP-004", "DEP-006"} and item.repair
            ][:16]
            if not candidates:
                raise ValueError("No supported manifest repair was found")
            refs = reviewed_priority(
                args,
                [
                    {"ref": ref, "rule": item.code, "severity": item.severity}
                    for ref, item in enumerate(candidates)
                ],
                task="Select the ROS 2 manifest repair to review first.",
                limit=1,
            )
            item = candidates[refs[0] if refs else 0]
            preview = preview_dependency_fix(
                scanned, item.code, item.path, item.line, item.col
            )
            _print_json(
                {
                    "mode": "provider" if refs else "local",
                    "diagnostic": item,
                    "digest": preview.digest,
                    "diff": preview.diff,
                    "files": preview.files,
                }
            )
            return 0
        if not all(
            (args.diagnostic_code, args.diagnostic_file, args.line, args.column)
        ):
            raise ValueError("Select a diagnostic code and its file, line and column")
        preview = preview_dependency_fix(
            scanned, args.diagnostic_code, args.diagnostic_file, args.line, args.column
        )
        return _complete_authoring_preview(preview, args.approve, as_json=True)
    else:
        from lens_workspace.launch_sources import resolve_launch_sources

        graph = extract_code_graph(scanned)
        sources = resolve_launch_sources(scanned)
        if args.action == "compare":
            if not args.snapshot:
                raise ValueError("Workspace comparison requires --snapshot")
            result = compare_runtime(
                graph,
                load_snapshot(args.snapshot),
                launch_sources=sources,
            )
        else:
            from lens_workspace.runtime_diff import launch_topics

            result = {**asdict(graph), "launch_topics": launch_topics(graph, sources)}
    _print_json(result)
    return 0


def migration_command(args: argparse.Namespace) -> int:
    if args.apply != (args.approve is not None):
        raise ValueError("Use --apply and --approve DIGEST together")
    if args.build_log and (args.prepare or args.apply):
        raise ValueError("Use --build-log with the migration report")
    if args.anthropic_config is not None and (args.prepare or args.apply):
        raise ValueError("Use the provider with the migration report to rank residuals")
    try:
        from lens_migrate import plan_migration, render_report
        from lens_migrate.apply import apply_migration, prepare_migration
    except ImportError as exc:
        raise ValueError(
            "Install the private migration package to use lens migrate"
        ) from exc
    if args.prepare or args.apply:
        preview = prepare_migration(args.path, args.from_distro, args.to_distro)
        patch = preview.patch
        if args.apply:
            branch, token = apply_migration(preview, args.approve)
            _print_json({"branch": branch, "digest": patch.digest, "undo_token": token})
        elif args.json:
            _print_json(
                {"digest": patch.digest, "files": patch.files, "diff": patch.diff}
            )
        else:
            print(patch.diff, end="")
            print(f"Review digest {patch.digest}")
        return 0
    report = plan_migration(args.path, args.from_distro, args.to_distro)
    build = None
    if args.build_log:
        from lens_workspace.build_log import read_colcon_log
        from lens_workspace.scanner import scan_workspace

        build = read_colcon_log(scan_workspace(args.path), args.build_log)
    prioritized = ()
    if args.anthropic_config is not None:
        from lens_cli.providers import reviewed_priority

        residuals = [
            item for item in report.findings if item.disposition != "auto_fixable"
        ][:16]
        refs = reviewed_priority(
            args,
            [
                {
                    "ref": ref,
                    "rule": item.rule_id,
                    "kind": item.kind,
                    "disposition": item.disposition,
                    "confidence": item.confidence,
                }
                for ref, item in enumerate(residuals)
            ],
            task="Prioritize the supplied ROS 2 migration residuals for manual review.",
            limit=4,
        )
        prioritized = tuple(residuals[ref] for ref in refs)
    if args.json:
        _print_json(
            {**asdict(report), "build_log": build, "provider_priority": prioritized}
            if build is not None or args.anthropic_config is not None
            else report
        )
    else:
        print(render_report(report, build=build, priority=prioritized))
    return 0


def register_authoring(commands) -> None:
    scaffold = commands.add_parser("scaffold", help="preview a reviewed ROS 2 scaffold")
    generate = commands.add_parser(
        "generate", help="preview a ROS 2 scaffold from a supported local prompt"
    )
    generate.add_argument("prompt")
    generate.add_argument(
        "--anthropic-config", type=Path, help="opt in to reviewed Anthropic generation"
    )
    generate.add_argument(
        "--provider-cap-microusd", type=int, help="authorized spend for this run"
    )
    generate.add_argument(
        "--provider-audit", type=Path, help="new private provider audit file"
    )
    generate.add_argument(
        "--provider-plan", type=Path, help="new file for the verified patch plan"
    )
    generate.add_argument(
        "--verify",
        choices=["humble", "jazzy", "lyrical"],
        help="build, lint, test and launch in an already installed local ROS image",
    )
    for command in (scaffold, generate):
        command.add_argument("--workspace", type=Path, default=Path.cwd())
        command.add_argument("--directory")
        command.add_argument(
            "--approve",
            help="apply only the patch matching this previously reviewed digest",
        )
        command.add_argument("--json", action="store_true")
    scaffold.add_argument(
        "template",
        choices=[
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
        ],
    )
    scaffold.add_argument("package_name")
    scaffold.add_argument("--node-name")
    scaffold.add_argument("--namespace", default="")
    scaffold.add_argument("--period-ms", type=int, default=1000)
    scaffold.add_argument("--distro", choices=["humble", "jazzy", "lyrical"])
    scaffold.add_argument(
        "--language",
        choices=["python", "cpp"],
        help="language for a service or action scaffold",
    )
    scaffold.set_defaults(handler=scaffold_command)
    generate.set_defaults(handler=generate_command)
    patch = commands.add_parser(
        "patch", help="preview, apply or undo a confined workspace change"
    )
    actions = patch.add_subparsers(dest="action", required=True)
    for operation in ("preview", "apply", "undo"):
        action = actions.add_parser(operation)
        action.add_argument("workspace", type=Path)
        action.add_argument("--json", action="store_true")
        if operation == "undo":
            action.add_argument("token")
        else:
            action.add_argument(
                "spec", type=Path, help="JSON mapping of relative paths to text or null"
            )
        if operation == "apply":
            action.add_argument("--approve", required=True)
        action.set_defaults(handler=patch_command)


def _authoring_preview(
    args: argparse.Namespace, changes: dict[str, bytes | None]
) -> int:
    try:
        from lens_workspace.authoring import preview_changes
    except ImportError as exc:
        raise ValueError(
            "Install the private workspace-analysis package to use authoring"
        ) from exc
    preview = preview_changes(args.workspace, changes)
    return _complete_authoring_preview(
        preview, getattr(args, "approve", None), as_json=args.json
    )


def _complete_authoring_preview(
    preview: "PatchPreview", approval: str | None, *, as_json: bool
) -> int:
    if approval is not None:
        from lens_workspace.authoring import apply_preview

        token = apply_preview(preview, expected_digest=approval)
        _print_json({"undo_token": token, "digest": preview.digest})
    elif as_json:
        _print_json(
            {"digest": preview.digest, "diff": preview.diff, "files": preview.files}
        )
    else:
        print(preview.diff, end="")
        print(f"Review digest {preview.digest}")
    return 0


def scaffold_command(args: argparse.Namespace) -> int:
    try:
        from lens_workspace.authoring_scaffold import (
            ScaffoldSpec,
            render_scaffold,
            with_workspace_conventions,
        )
    except ImportError as exc:
        raise ValueError(
            "Install the private workspace-analysis package to use scaffolds"
        ) from exc
    spec = ScaffoldSpec(
        template=args.template,
        package_name=args.package_name,
        node_name=args.node_name,
        directory=args.directory,
        namespace=args.namespace,
        period_ms=args.period_ms,
        language=args.language,
        distro=args.distro,
    )
    return _authoring_preview(
        args, render_scaffold(with_workspace_conventions(spec, args.workspace))
    )


def generate_command(args: argparse.Namespace) -> int:
    try:
        from lens_workspace.authoring import preview_changes
        from lens_workspace.authoring_scaffold import (
            render_scaffold,
            with_workspace_conventions,
        )
        from lens_workspace.scaffold_intent import parse_scaffold_intent
        from lens_workspace.scaffold_verify import verify_scaffold
    except ImportError as exc:
        raise ValueError(
            "Install the private workspace-analysis package to use scaffolds"
        ) from exc
    spec = parse_scaffold_intent(args.prompt, directory=args.directory)
    spec = with_workspace_conventions(spec, args.workspace)
    preview = preview_changes(args.workspace, render_scaffold(spec))
    if args.verify is None:
        return _complete_authoring_preview(preview, args.approve, as_json=args.json)
    result = verify_scaffold(spec, args.verify)
    if args.approve is not None and result.passed:
        from lens_workspace.authoring import apply_preview

        token = apply_preview(preview, expected_digest=args.approve)
        _print_json(
            {"undo_token": token, "digest": preview.digest, "verification": result}
        )
    elif args.json:
        _print_json(
            {
                "digest": preview.digest,
                "diff": preview.diff,
                "files": preview.files,
                "verification": result,
            }
        )
    else:
        print(result.log, end="")
        if result.passed:
            _complete_authoring_preview(preview, None, as_json=False)
    return 0 if result.passed else 1


def patch_command(args: argparse.Namespace) -> int:
    if args.action == "undo":
        try:
            from lens_workspace.authoring import undo_patch
        except ImportError as exc:
            raise ValueError(
                "Install the private workspace-analysis package to undo patches"
            ) from exc
        undo_patch(args.workspace, args.token)
        if args.json:
            _print_json({"status": "restored"})
        else:
            print("Workspace restored")
        return 0
    with args.spec.open("rb") as stream:
        maximum = 16 * 1024 * 1024
        body = stream.read(maximum + 1)
    if len(body) > maximum:
        raise ValueError("Patch document exceeds 16 MiB")
    mapping = json.loads(body)
    if not isinstance(mapping, dict) or not all(
        value is None or isinstance(value, str) for value in mapping.values()
    ):
        raise ValueError("Use a JSON mapping of relative paths to text or null")
    return _authoring_preview(
        args,
        {
            path: value.encode() if value is not None else None
            for path, value in mapping.items()
        },
    )
