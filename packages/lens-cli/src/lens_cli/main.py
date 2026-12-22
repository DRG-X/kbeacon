"""Command-line entry point for local ROS diagnostics."""

import argparse
import json
import math
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import get_args
from urllib.parse import quote

import uvicorn
from lens_core.diagnostics import HealthReport, health_report, qos_report
from lens_core.models import Snapshot
from lens_core.qos_advice import QosRole
from lens_core.rules import evaluate_snapshot
from lens_core.rules.rate_baseline import RateBaseline
from lens_core.rules.rule_files import load_custom_rules
from lens_server.app import MAX_AGENT_MESSAGE, create_app
from lens_server.bags import BagService
from lens_server.control import CommandBroker
from lens_server.copilot import READ_LIMITS
from lens_server.knowledge import log_signatures, qos_profiles
from lens_server.reviewed_dashboard import ReviewedDashboard
from lens_server.store import SnapshotStore
from lens_server.suppressions import apply_suppressions, load_suppressions
from lens_server.workspace import WorkspaceService
from pydantic import ValidationError

from lens_cli import startup
from lens_cli.connection import (
    DEFAULT_SERVER,
    LOOPBACK,
    Api,
    ConnectionFailure,
    load_snapshot,
    relay,
    ros_process,
    signal_ros,
    snapshots,
    write_controls,
)
from lens_cli.network import network_command, register_network, validate_network
from lens_cli.offline import (
    bag_command,
    migration_command,
    register_authoring,
    register_bag,
    workspace_command,
)
from lens_cli.output import diagnosis, exceeds, graph_document
from lens_cli.providers import dashboard_provider


def _duration(value: str) -> float:
    try:
        seconds = float(value.removesuffix("s"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "expected a window in seconds, such as 10s"
        ) from exc
    if not math.isfinite(seconds) or not 0 < seconds <= 300:
        raise argparse.ArgumentTypeError(
            "expected a window over zero and at most 300 seconds"
        )
    return seconds


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a numeric port") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("expected a port from 1 to 65535")
    return port


def _base_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--server", default=os.environ.get("ROSLENS_SERVER", DEFAULT_SERVER)
    )
    command.add_argument("--source")
    command.add_argument("--json", action="store_true", help="write structured JSON")


def _serve_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--port", type=_port, default=7777)
    command.add_argument(
        "--database", type=Path, default=Path(".lens/observations.sqlite3")
    )
    command.add_argument("--bag-root", type=Path)
    command.add_argument("--workspace-root", type=Path)
    command.add_argument(
        "--workspace-write",
        action="store_true",
        help="enable reviewed scaffold edits from the loopback dashboard",
    )
    command.add_argument(
        "--ignore-file", type=Path, help="load expiring finding suppressions"
    )
    command.add_argument(
        "--rate-baseline",
        type=Path,
        help="learn stable topic rates from an earlier snapshot",
    )
    command.add_argument(
        "--rule-file",
        type=Path,
        action="append",
        default=[],
        help="add a local YAML threshold rule",
    )
    command.add_argument(
        "--generation-distro",
        choices=["humble", "jazzy", "lyrical"],
        help="enable isolated scaffold verification from the loopback dashboard",
    )
    command.add_argument(
        "--anthropic-config",
        "--provider-config",
        type=Path,
        help="enable locally reviewed dashboard requests",
    )
    command.add_argument(
        "--provider-cap-microusd", type=int, help="authorized dashboard session budget"
    )
    command.add_argument(
        "--provider-audit", type=Path, help="new private dashboard provider audit file"
    )
    command.add_argument("--ui-directory", type=Path)
    command.add_argument("--snapshot", type=Path)
    command.add_argument("--open", action="store_true")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="lens", description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="tour two recorded graphs on loopback")
    demo.add_argument("--port", type=_port, default=7777)
    demo.add_argument("--ui-directory", type=Path)
    demo.add_argument("--open", action=argparse.BooleanOptionalAction, default=True)
    setup = commands.add_parser(
        "setup", help="check the local ROS and dashboard environment"
    )
    setup.add_argument("--port", type=_port, default=7777)
    update = commands.add_parser("update", help="check PyPI only on explicit request")
    update.add_argument("--check", action="store_true", required=True)
    support = commands.add_parser(
        "support-bundle", help="save a redacted local diagnostics archive"
    )
    support.add_argument("--output", type=Path, default=Path("roslens-support.tar.gz"))
    support.add_argument(
        "--snapshot", type=Path, help="include aggregate findings from this snapshot"
    )
    server = commands.add_parser(
        "server", help="serve local diagnostics and the dashboard"
    )
    _serve_options(server)
    server.add_argument("--host", default="127.0.0.1")
    up = commands.add_parser("up", help="start the ROS observer and local dashboard")
    _serve_options(up)
    up.add_argument("--no-open", dest="open", action="store_false")
    up.set_defaults(host="127.0.0.1", open=False)
    up.add_argument("--source", default="local")
    agent = commands.add_parser(
        "agent", help="relay the ROS observer to an authenticated server"
    )
    _base_options(agent)
    agent.add_argument(
        "--token", help="agent bearer token, defaults to ROSLENS_AGENT_TOKEN"
    )

    doctor = commands.add_parser("doctor", help="evaluate deterministic diagnostics")
    _base_options(doctor)
    origin = doctor.add_mutually_exclusive_group()
    origin.add_argument(
        "--live", action="store_true", help="sample the sourced local ROS graph"
    )
    origin.add_argument(
        "--snapshot", type=Path, help="evaluate a captured snapshot offline"
    )
    origin.add_argument("--bag", type=Path, help="diagnose a local recording")
    origin.add_argument(
        "--workspace", type=Path, help="diagnose a local source workspace"
    )
    doctor.add_argument("--bag-cache", type=Path, help="index cache for --bag")
    doctor.add_argument("--window", type=_duration, default=10.0)
    doctor.add_argument(
        "--rate-baseline",
        type=Path,
        help="compare topic rates with a separate stable snapshot",
    )
    doctor.add_argument(
        "--ignore-file",
        type=Path,
        help="use expiring suppressions with --live or --snapshot",
    )
    doctor.add_argument(
        "--rule-file",
        type=Path,
        action="append",
        default=[],
        help="evaluate a local YAML threshold rule with --live or --snapshot",
    )
    doctor.add_argument(
        "--format", choices=["text", "json", "sarif", "md", "html"], default="text"
    )
    doctor.add_argument(
        "--fail-on",
        choices=["never", "info", "warning", "error", "critical"],
        default="error",
    )
    register_network(doctor)

    graph = commands.add_parser("graph", help="export the observed ROS graph")
    _base_options(graph)
    graph.add_argument("--snapshot", type=Path)
    graph.add_argument("--format", choices=["dot", "mermaid", "json"], default="json")
    topics = commands.add_parser("topics", help="inspect topics and measurements")
    _base_options(topics)
    topics.add_argument("--watch", action="store_true")
    tf = commands.add_parser(
        "tf", help="inspect observed TF frames and related diagnostics"
    )
    _base_options(tf)
    tf.add_argument("--check", action="store_true")
    tf.add_argument("--lookup", nargs=2, metavar=("SOURCE_FRAME", "TARGET_FRAME"))
    qos = commands.add_parser("qos", help="inspect observed endpoint QoS")
    _base_options(qos)
    qos.add_argument("topic", nargs="?")
    qos.add_argument("--snapshot", type=Path, help="inspect a saved capture offline")
    qos.add_argument(
        "--role", choices=get_args(QosRole), help="override the topic role"
    )
    qos.add_argument("--workspace", type=Path, help="workspace for a reviewed QoS diff")
    qos.add_argument("--subscriber", help="fully qualified subscription node to review")
    qos.add_argument(
        "--approve", metavar="DIGEST", help="apply the exact reviewed QoS diff"
    )
    logs = commands.add_parser("logs", help="read observed ROS logs")
    _base_options(logs)
    logs.add_argument("--follow", action="store_true")
    ask = commands.add_parser(
        "ask", help="find matching evidence from deterministic diagnostics"
    )
    _base_options(ask)
    ask.add_argument("question")
    ask.add_argument("--mode", choices=READ_LIMITS, default="ask")
    ask.add_argument("--bag", type=Path, help="answer from an indexed recording")
    ask.add_argument("--bag-cache", type=Path, help="index cache for --bag")
    ask.add_argument(
        "--anthropic-config",
        "--provider-config",
        type=Path,
        help="opt in to reviewed Anthropic requests",
    )
    ask.add_argument(
        "--provider-cap-microusd", type=int, help="authorized spend for this run"
    )
    ask.add_argument(
        "--provider-audit", type=Path, help="new private provider audit file"
    )
    tui = commands.add_parser("tui", help="use diagnostic views in a terminal")
    _base_options(tui)
    tui.add_argument("--snapshot", type=Path)
    mcp = commands.add_parser("mcp", help="serve read-only evidence tools over MCP")
    _base_options(mcp)
    mcp.add_argument(
        "mcp_action",
        nargs="?",
        choices=["install"],
        help="print a client configuration",
    )
    mcp.add_argument(
        "--client",
        choices=["claude-code", "claude-desktop", "cursor", "vscode", "codex"],
    )
    mcp.add_argument("--host", help="HTTP bind address (default 127.0.0.1)")
    mcp.add_argument("--port", type=_port, help="HTTP port (default 8000)")
    mcp.add_argument(
        "--transport", choices=["stdio", "streamable-http"], default="stdio"
    )
    mcp.add_argument(
        "--workspace-root",
        type=Path,
        help="enable local manifest patch previews over stdio",
    )
    workspace = commands.add_parser(
        "workspace", help="inspect a workspace without executing its code"
    )
    workspace.add_argument(
        "action",
        choices=[
            "scan",
            "graph",
            "launch-graph",
            "compare",
            "diagnose",
            "conventions",
            "build-log",
            "fix",
        ],
    )
    workspace.add_argument("path", type=Path)
    workspace.add_argument("--snapshot", type=Path)
    workspace.add_argument(
        "--log", type=Path, help="saved colcon console output for build-log"
    )
    workspace.add_argument(
        "--from", dest="catalogue_from", help="source ROS distro for deprecation checks"
    )
    workspace.add_argument(
        "--to", dest="catalogue_to", help="target ROS distro for deprecation checks"
    )
    workspace.add_argument(
        "--rosdep-distro",
        choices=["humble", "jazzy", "lyrical"],
        help="check dependency keys in the local rosdep cache for this distro",
    )
    workspace.add_argument("--diagnostic-code", choices=["DEP-004", "DEP-006"])
    workspace.add_argument("--diagnostic-file")
    workspace.add_argument("--line", type=int)
    workspace.add_argument("--column", type=int)
    workspace.add_argument("--approve", help="apply only the reviewed fix digest")
    workspace.add_argument(
        "--anthropic-config", type=Path, help="rank reviewed manifest fixes"
    )
    workspace.add_argument(
        "--provider-cap-microusd", type=int, help="authorized spend for this run"
    )
    workspace.add_argument(
        "--provider-audit", type=Path, help="new private provider audit file"
    )
    register_bag(commands.add_parser("bag", help="analyze recorded ROS 2 bags locally"))
    register_authoring(commands)

    migrate = commands.add_parser(
        "migrate", help="preview sourced ROS distribution changes"
    )
    migrate.add_argument("path", type=Path)
    migrate.add_argument("--from", dest="from_distro", required=True)
    migrate.add_argument("--to", dest="to_distro", required=True)
    migrate.add_argument("--json", action="store_true")
    migrate.add_argument(
        "--anthropic-config", type=Path, help="rank residual catalogue findings"
    )
    migrate.add_argument(
        "--provider-cap-microusd", type=int, help="authorized spend for this run"
    )
    migrate.add_argument(
        "--provider-audit", type=Path, help="new private provider audit file"
    )
    migration_action = migrate.add_mutually_exclusive_group()
    migration_action.add_argument(
        "--prepare", action="store_true", help="preview patch with review digest"
    )
    migration_action.add_argument(
        "--apply", action="store_true", help="apply reviewed edits on a new Git branch"
    )
    migrate.add_argument("--approve", help="review digest for --apply")
    migrate.add_argument(
        "--build-log", type=Path, help="include evidence from a saved colcon log"
    )

    try:
        from lens_ci.cli import register
    except ImportError:
        pass
    else:
        register(
            commands.add_parser("ci", help="capture and compare regression reports"),
            reviewed_provider=True,
        )
    return root


def _dashboard_path(explicit: Path | None) -> Path | None:
    if explicit is not None:
        if not (explicit / "index.html").is_file():
            raise ValueError("The dashboard directory must contain index.html")
        return explicit
    for directory in (Path(__file__).parent / "dashboard", Path("packages/web/dist")):
        if (directory / "index.html").is_file():
            return directory
    return None


def _demo(args: argparse.Namespace) -> int:
    # Never pass live roots, writable services, tokens or provider settings into a replay.
    replay = parser().parse_args(["server"])
    replay.command = "demo"
    replay.ui_directory = args.ui_directory
    replay.port = args.port
    replay.open = args.open
    return _serve(replay, None, None, None)


class _EmptyGraph(Exception):
    pass


def _run_server(args: argparse.Namespace) -> int:
    access_token = os.environ.get("ROSLENS_ACCESS_TOKEN")
    agent_token = os.environ.get("ROSLENS_AGENT_TOKEN")
    if args.host not in LOOPBACK and (not access_token or not agent_token):
        raise ValueError(
            "A remote bind requires ROSLENS_ACCESS_TOKEN and ROSLENS_AGENT_TOKEN"
        )
    if args.generation_distro and (
        args.host not in LOOPBACK or not args.workspace_root
    ):
        raise ValueError(
            "--generation-distro requires a loopback bind and --workspace-root"
        )
    if args.workspace_write and (
        args.host not in LOOPBACK or not args.workspace_root or access_token
    ):
        raise ValueError(
            "--workspace-write requires local dashboard access and --workspace-root"
        )
    if args.anthropic_config and (args.host not in LOOPBACK or access_token):
        raise ValueError("Dashboard provider review requires local dashboard access")
    if args.command == "up" and args.snapshot is None:
        args.observer = startup.observer()
        if not args.observer:
            print(
                "No working ROS observer. Run roslens setup for live use. Starting recorded demo.",
                flush=True,
            )
            return _demo(args)
    try:
        with dashboard_provider(args) as reviewed_dashboard:
            return _serve(args, access_token, agent_token, reviewed_dashboard)
    except _EmptyGraph:
        print(
            "No nodes discovered. Check ROS_DOMAIN_ID and run roslens setup. Starting recorded demo.",
            flush=True,
        )
        return _demo(args)


def _serve(
    args: argparse.Namespace,
    access_token: str | None,
    agent_token: str | None,
    reviewed_dashboard: ReviewedDashboard | None,
) -> int:
    directory = _dashboard_path(args.ui_directory)
    demo = args.command == "demo"
    url = f"http://127.0.0.1:{args.port}" + ("/?demo=1" if demo else "")
    if args.host in LOOPBACK and not startup.available(args.port):
        raise ValueError(
            f"Port {args.port} unavailable. Run roslens setup --port {args.port}"
        )
    if (args.open or demo) and directory is None:
        raise ValueError(
            "Build the dashboard with npm run build --prefix packages/web or pass --ui-directory"
        )
    rules = load_custom_rules(args.rule_file)
    suppressions = load_suppressions(args.ignore_file)
    baseline = (
        RateBaseline(load_snapshot(args.rate_baseline)) if args.rate_baseline else None
    )
    if not demo:
        args.database.parent.mkdir(parents=True, exist_ok=True)
    store = SnapshotStore(
        None if demo else args.database,
        extra_rules=rules,
        suppressions=suppressions,
        rate_baseline=baseline,
    )
    if demo:
        startup.seed_demo(store)
    observed = threading.Event()
    empty = False
    worker = None
    process_lock = threading.Lock()
    collector: subprocess.Popen | None = None
    stopping = threading.Event()
    commands = CommandBroker()
    errors: list[str] = []
    application = create_app(
        snapshot=load_snapshot(args.snapshot) if args.snapshot else None,
        store=store,
        commands=commands,
        workspace=WorkspaceService(
            args.workspace_root,
            generation_distro=args.generation_distro,
            enable_writes=args.workspace_write,
        )
        if args.workspace_root
        else None,
        bags=BagService(args.bag_root, args.database.parent / "bags")
        if args.bag_root
        else None,
        agent_token=agent_token,
        access_token=access_token,
        reviewed_dashboard=reviewed_dashboard,
        ui_directory=directory,
        keyring_enabled=not demo
        and args.host in LOOPBACK
        and not access_token
        and os.environ.get("ROSLENS_KEYRING") == "1",
        product_origin=os.environ.get("PRODUCT_URL"),
        allowed_hosts=sorted(LOOPBACK) if args.host in LOOPBACK else None,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            application,
            host=args.host,
            port=args.port,
            access_log=False,
            ws_max_size=MAX_AGENT_MESSAGE,
        )
    )

    def collect() -> None:
        nonlocal collector, empty
        try:
            with ros_process(
                args.source, control=True, launch=args.observer
            ) as process:
                with process_lock:
                    collector = process
                    if stopping.is_set():
                        return
                for snapshot in snapshots(process):
                    if stopping.is_set():
                        return
                    if not observed.is_set() and not snapshot.nodes:
                        empty = True
                        return
                    store.record(snapshot)
                    observed.set()
                    write_controls(process, commands.take(snapshot.source_id))
        except (ConnectionFailure, OSError) as exc:
            if not stopping.is_set():
                errors.append(str(exc))
                server.should_exit = True
        finally:
            with process_lock:
                collector = None
            observed.set()

    def open_when_ready() -> None:
        while not server.started and not server.should_exit:
            time.sleep(0.05)
        if server.started:
            webbrowser.open(url)

    try:
        if args.command == "up" and args.snapshot is None:
            worker = threading.Thread(target=collect, daemon=True)
            worker.start()
            if not observed.wait(timeout=30):
                raise ConnectionFailure("ROS discovery timed out. Run roslens setup")
            if errors:
                raise ConnectionFailure(errors[0] + ". Run roslens setup")
            if empty:
                raise _EmptyGraph
            if collector is None:
                raise ConnectionFailure("Observer exited. Run roslens setup")
        if args.command in {"demo", "up"}:
            print("Recorded demo:" if demo else "Dashboard:", url, flush=True)
        if args.open:
            threading.Thread(target=open_when_ready, daemon=True).start()
        server.run()
    finally:
        server.should_exit = True
        stopping.set()
        with process_lock:
            if collector is not None:
                signal_ros(collector)
        if worker is not None:
            worker.join(timeout=5)
        if worker is None or not worker.is_alive():
            store.close()
    if errors:
        raise ConnectionFailure(errors[0])
    return 0 if server.started else 4


def _view(values, *, watch: bool) -> None:
    previous: str | None = None
    while True:
        encoded = json.dumps(values(), indent=None if watch else 2, ensure_ascii=True)
        if encoded != previous:
            print(encoded, flush=True)
            previous = encoded
        if not watch:
            return
        time.sleep(1)


def _doctor(args: argparse.Namespace, api: Api) -> int:
    if args.bag_cache is not None:
        raise ValueError("Use --bag-cache with lens doctor --bag")
    if args.rule_file and (args.network or not (args.snapshot or args.live)):
        raise ValueError("Use --rule-file with lens doctor --snapshot or --live")
    if args.ignore_file and (args.network or not (args.snapshot or args.live)):
        raise ValueError("Use --ignore-file with lens doctor --snapshot or --live")
    if args.rate_baseline and (args.network or not (args.snapshot or args.live)):
        raise ValueError("Use --rate-baseline with lens doctor --snapshot or --live")
    rules = load_custom_rules(args.rule_file)
    suppressions = load_suppressions(args.ignore_file)
    baseline = (
        RateBaseline(load_snapshot(args.rate_baseline)) if args.rate_baseline else None
    )
    if args.network:
        return network_command(args)
    if args.snapshot:
        snapshot = load_snapshot(args.snapshot)
    elif args.live:
        with ros_process(
            args.source or "doctor", window=args.window, once=True
        ) as process:
            if process.stdout is None:
                raise ConnectionFailure("Cannot read the ROS recorder output")
            try:
                data, _ = process.communicate(timeout=args.window + 5)
            except subprocess.TimeoutExpired as exc:
                raise ConnectionFailure("ROS capture exceeded its time budget") from exc
            if len(data) > MAX_AGENT_MESSAGE or process.returncode:
                raise ConnectionFailure(
                    "ROS recorder failed to capture a valid snapshot"
                )
        snapshot = Snapshot.model_validate_json(data)
    else:
        report = HealthReport.model_validate(
            api.request("/doctor/run", method="POST", source=args.source)
        )
        print(diagnosis(report, "json" if args.json else args.format))
        return int(exceeds(report, args.fail_on))
    if baseline is not None and not baseline.matches_capture(snapshot):
        raise ValueError(
            "Select an earlier rate baseline with the same source, ROS distro and middleware"
        )
    report = health_report(
        snapshot,
        apply_suppressions(
            evaluate_snapshot(
                snapshot,
                settings=baseline.settings(snapshot) if baseline is not None else None,
                log_signatures=log_signatures(),
                extra_rules=rules,
            ),
            suppressions,
        ),
    )
    print(diagnosis(report, "json" if args.json else args.format))
    return int(exceeds(report, args.fail_on))


def _qos(args: argparse.Namespace, api: Api) -> int:
    topic = "/" + args.topic.lstrip("/") if args.topic is not None else None
    if args.role and not topic:
        raise ValueError("Select a topic when overriding its role")
    if (
        args.workspace is not None
        or args.subscriber is not None
        or args.approve is not None
    ):
        if not topic or args.workspace is None or not args.subscriber or args.role:
            raise ValueError(
                "Select a topic, --workspace and --subscriber for a QoS diff"
            )
        try:
            from lens_workspace import scan_workspace
            from lens_workspace.authoring import apply_preview
            from lens_workspace.qos_fix import preview_qos_fix
        except ImportError as exc:
            raise ValueError("Install the private workspace analysis package") from exc
        snapshot = (
            load_snapshot(args.snapshot) if args.snapshot else api.snapshot(args.source)
        )
        preview = preview_qos_fix(
            scan_workspace(args.workspace), snapshot, topic, args.subscriber
        )
        result = {
            "digest": preview.digest,
            "files": [item.path for item in preview.files],
            "diff": preview.diff,
        }
        if args.approve is not None:
            result["undo_token"] = apply_preview(preview, expected_digest=args.approve)
        _view(lambda: result, watch=False)
        return 0
    if topic is not None and args.snapshot is None:
        _view(
            lambda: api.request(
                "/qos/" + quote(topic.lstrip("/"), safe="/"),
                source=args.source,
                query={"role": args.role} if args.role else None,
            ),
            watch=False,
        )
        return 0
    snapshot = (
        load_snapshot(args.snapshot) if args.snapshot else api.snapshot(args.source)
    )
    profiles = qos_profiles()
    if topic is not None:
        report = qos_report(snapshot, topic, profiles=profiles, role=args.role)
        if report is None:
            raise ValueError("Topic not observed in the selected capture")
        _view(lambda: report.model_dump(mode="json"), watch=False)
    else:
        _view(
            lambda: [
                report.model_dump(mode="json")
                for item in snapshot.topics
                if (report := qos_report(snapshot, item.name, profiles=profiles))
                is not None
            ],
            watch=False,
        )
    return 0


def execute(args: argparse.Namespace) -> int:
    if args.command == "support-bundle":
        from lens_cli.support import support_bundle

        support_bundle(args.output, args.snapshot)
        print(f"Saved the local support bundle to {args.output}")
        return 0
    if args.command == "demo":
        return _demo(args)
    if args.command == "setup":
        return startup.setup(args.port, _dashboard_path(None))
    if args.command == "update":
        return startup.check_update()
    if args.command in {"server", "up"}:
        return _run_server(args)
    if args.command == "ci" and getattr(args, "anthropic_config", None) is not None:
        from lens_cli.providers import reviewed_digest

        return reviewed_digest(args)
    if args.command == "generate" and args.anthropic_config is not None:
        from lens_cli.providers import reviewed_generate

        return reviewed_generate(args)
    if getattr(args, "handler", None) is not None:
        return args.handler(args)
    if args.command == "workspace":
        return workspace_command(args)
    if args.command == "bag":
        return bag_command(args)
    if args.command == "migrate":
        return migration_command(args)
    if args.command == "doctor" and (
        args.bag is not None or args.workspace is not None
    ):
        from lens_cli.offline import offline_doctor

        return offline_doctor(args)
    if args.command == "ask":
        if args.bag is not None:
            if args.anthropic_config is not None:
                raise ValueError(
                    "Anthropic review currently supports live graph questions"
                )
            from lens_cli.offline import offline_ask

            return offline_ask(args)
        if args.bag_cache is not None:
            raise ValueError("Use --bag-cache with lens ask --bag")
    api = Api(args.server, os.environ.get("ROSLENS_ACCESS_TOKEN"))
    source = args.source
    if args.command == "agent":
        token = args.token or os.environ.get("ROSLENS_AGENT_TOKEN")
        if not token:
            raise ValueError("Set ROSLENS_AGENT_TOKEN or provide an agent bearer token")
        relay(source or "local", args.server, token)
    elif args.command == "doctor":
        return _doctor(args, api)
    elif args.command == "graph":
        snapshot = (
            load_snapshot(args.snapshot) if args.snapshot else api.snapshot(source)
        )
        print(graph_document(snapshot, "json" if args.json else args.format))
    elif args.command == "topics":
        _view(lambda: api.request("/topics", source=source), watch=args.watch)
    elif args.command == "logs":
        _view(lambda: api.request("/logs", source=source), watch=args.follow)
    elif args.command == "qos":
        return _qos(args, api)
    elif args.command == "tf":
        if args.lookup:
            _view(
                lambda: api.request(
                    "/tf/lookup",
                    method="POST",
                    source=source,
                    body=dict(zip(("source_frame", "target_frame"), args.lookup)),
                ),
                watch=False,
            )
        elif args.check:
            snapshot = api.snapshot(source)
            _view(
                lambda: [
                    item.model_dump(mode="json")
                    for item in evaluate_snapshot(snapshot)
                    if item.category == "tf"
                ],
                watch=False,
            )
        else:
            _view(lambda: api.request("/tf", source=source), watch=False)
    elif args.command == "ask":
        if args.anthropic_config is not None:
            from lens_cli.providers import reviewed_answer

            response = reviewed_answer(args, api)
        else:
            response = api.request(
                "/ai/answer",
                method="POST",
                body={
                    "question": args.question,
                    "mode": args.mode,
                    "source": source,
                    "local_only": True,
                },
            )
        if args.json:
            print(json.dumps(response, indent=2, ensure_ascii=True))
        else:
            print(response["answer"])
            for ref in response.get("references", []):
                print(
                    f"\n{ref['title']} · {ref['url']}\n{ref['excerpt']}\n{ref['attribution']}"
                )
    elif args.command == "tui":
        try:
            from lens_cli.terminal import LensTerminal
        except ImportError as exc:
            raise ValueError("Install the roslens wheel with its tui extra") from exc
        snapshot = (
            load_snapshot(args.snapshot) if args.snapshot else api.snapshot(source)
        )
        refresh = None if args.snapshot else lambda: api.snapshot(source)
        LensTerminal(snapshot, refresh).run()
    elif args.command == "mcp":
        from lens_cli.mcp_entry import run_mcp

        run_mcp(args, api)
    return 0


def main(argv: list[str] | None = None) -> int:
    commands = parser()
    args = commands.parse_args(argv)
    if args.command == "doctor":
        validate_network(args, commands)
    try:
        return execute(args)
    except ConnectionFailure as exc:
        print(f"lens: {exc}", file=sys.stderr)
        return 3
    except (ValueError, ValidationError) as exc:
        print(f"lens: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"lens: {exc}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
