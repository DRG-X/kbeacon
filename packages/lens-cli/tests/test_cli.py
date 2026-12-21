import asyncio
import json
import runpy
import subprocess
from pathlib import Path
from shutil import copytree

import pytest
from lens_cli.connection import Api, endpoint
from lens_cli.main import main
from lens_cli.mcp_tools import create_mcp

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "snapshots"


def test_doctor_live_evaluates_one_shot_topic_measurements(
    tmp_path, capsys, monkeypatch
):
    agent = tmp_path / "lens_agent"
    agent.mkdir()
    (agent / "__init__.py").touch()
    (tmp_path / "rclpy.py").touch()
    baseline = json.loads((FIXTURES / "jazzy-fastrtps-healthy.json").read_text())
    baseline["source_id"] = "one-shot"
    topic = next(item for item in baseline["topics"] if item["name"] == "/chatter")
    topic["stats"] = {
        "topic": "/chatter",
        "window_s": 10,
        "hz_avg": 3,
        "hz_min": 2.8,
        "hz_max": 3.2,
        "jitter_cv": 0.04,
        "bw_bytes_s": 75,
        "msg_count": 30,
        "last_msg_age_ms": 100,
        "monitor_mode": "rate_only",
    }
    (agent / "live.py").write_text(
        "import sys\n"
        "assert sys.argv[1:] == ['--source-id', 'one-shot', "
        "'--discovery-seconds', '10.0', '--once']\n"
        f"print({json.dumps(baseline)!r})\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    rule = tmp_path / "rule.yaml"
    rule.write_text(
        "version: 1\nid: CUSTOM-CHATTER\ntitle: Low chatter rate\nseverity: error\n"
        "metric: topic_rate_hz\ntopic: /chatter\ncompare: below\nlimit: 5\n"
        "check: Inspect the chatter publisher.\n"
    )
    command = ["doctor", "--live", "--source", "one-shot", "--rule-file", str(rule)]
    assert main([*command, "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    finding = next(
        item for item in report["findings"] if item["rule_id"] == "CUSTOM-CHATTER"
    )
    assert report["source_id"] == "one-shot"
    assert finding["evidence"][0]["payload"]["measured"] == 3


def test_doctor_workspace_reports_exact_locations_and_thresholds(capsys, monkeypatch):
    monkeypatch.setenv("ROSLENS_SERVER", "unused-for-offline-analysis")
    command = ["doctor", "--workspace", str(FIXTURES.parent / "ws_dep_checks")]
    assert main([*command, "--format", "sarif"]) == 1
    output = json.loads(capsys.readouterr().out)
    entry = next(
        item for item in output["runs"][0]["results"] if item["ruleId"] == "DEP-004"
    )
    assert entry["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "broken_interfaces/CMakeLists.txt"},
        "region": {"startLine": 4, "startColumn": 1},
    }
    assert main([*command, "--fail-on", "never"]) == 0
    assert "broken_interfaces/CMakeLists.txt:4:1" in capsys.readouterr().out


def test_qos_advice_and_source_review_work_offline(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ROSLENS_SERVER", "unused-for-offline-analysis")
    fixture = FIXTURES.parent / "ws_qos_advisor"
    command = [
        "qos",
        "/lab/state",
        "--snapshot",
        str(fixture / "jazzy-fastrtps-before.json"),
    ]
    assert main([*command, "--role", "latched"]) == 0
    advice = json.loads(capsys.readouterr().out)["advice"]
    assert advice["role"] == "latched" and advice["profile"]["depth"] == 1
    source = tmp_path / "reader.py"
    original = (fixture / "reader.py").read_bytes()
    source.write_bytes(original)
    review_command = [
        *command,
        "--workspace",
        str(tmp_path),
        "--subscriber",
        "/lab/reader",
    ]
    assert main(review_command) == 0
    review = json.loads(capsys.readouterr().out)
    assert review["files"] == ["reader.py"]
    assert "reliability=Reliability.BEST_EFFORT" in review["diff"]
    assert source.read_bytes() == original
    source.write_bytes(original + b"\n# Saved after review.\n")
    assert main([*review_command, "--approve", review["digest"]]) == 2
    assert source.read_bytes().endswith(b"# Saved after review.\n")
    source.write_bytes(original)
    assert main([*review_command, "--approve", review["digest"]]) == 0
    receipt = json.loads(capsys.readouterr().out)["undo_token"]
    assert source.read_bytes() == original.replace(
        b"Reliability.RELIABLE", b"Reliability.BEST_EFFORT"
    )
    assert main(["patch", "undo", str(tmp_path), receipt]) == 0
    assert source.read_bytes() == original


@pytest.mark.parametrize("name", ["anomalies.mcap", "anomalies_sqlite"])
def test_doctor_bag_reports_recorded_findings_offline(
    name, tmp_path, capsys, monkeypatch
):
    monkeypatch.setenv("ROSLENS_SERVER", "unused-for-offline-analysis")
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    generate = runpy.run_path(str(FIXTURES.parent / "bags/generate.py"))
    generate["generate_anomalies"](recordings)
    command = [
        "doctor",
        "--bag",
        str(recordings / name),
        "--bag-cache",
        str(tmp_path / "cache"),
        "--format",
        "json",
    ]
    assert main([*command, "--fail-on", "warning"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert all(
        finding["source_id"] == output["source_id"] for finding in output["findings"]
    )
    assert {"BAG-001", "BAG-002", "BAG-003"} <= {
        finding["rule_id"] for finding in output["findings"]
    }


def test_ask_bag_returns_cited_evidence_without_a_server(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ROSLENS_SERVER", "unused-for-offline-analysis")
    recordings = tmp_path / "recordings"
    runpy.run_path(str(FIXTURES.parent / "bags/generate.py"))["generate"](recordings)
    assert (
        main(
            [
                "ask",
                "How many messages were recorded on /reading?",
                "--bag",
                str(recordings / "sample.mcap"),
                "--bag-cache",
                str(tmp_path / "cache"),
                "--json",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "answered"
    assert result["tool_calls"] == ["bag_query"]
    [evidence] = result["evidence"]
    assert evidence["value"] == 4
    assert evidence["query"]["topic"] == "/reading"


def test_reviewed_migration_creates_a_new_branch_and_can_restore_sources(
    tmp_path, capsys
):
    workspace = tmp_path / "workspace"
    copytree(FIXTURES.parent / "ws_api_deprecation", workspace)
    source = workspace / "api_deprecation_fixture/src/legacy.cpp"
    original = source.read_bytes()
    report = workspace / "MIGRATION_REPORT.md"

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(workspace), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()

    git("init", "-b", "main")
    git("add", ".")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-m",
        "Test fixture",
    )
    base = git("rev-parse", "HEAD")
    command = ["migrate", str(workspace), "--from", "humble", "--to", "jazzy"]
    assert main([*command, "--prepare", "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert "tf2_geometry_msgs.hpp" in preview["diff"]
    assert not report.exists() and source.read_bytes() == original
    assert main([*command, "--apply", "--approve", "0" * 64]) == 2
    assert git("branch", "--show-current") == "main"
    capsys.readouterr()
    source.write_bytes(original + b"\n// source changed after review\n")
    assert main([*command, "--apply", "--approve", preview["digest"]]) == 2
    assert git("branch", "--show-current") == "main" and not report.exists()
    capsys.readouterr()
    source.write_bytes(original)
    assert main([*command, "--apply", "--approve", preview["digest"]]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert git("branch", "--show-current") == receipt["branch"]
    assert git("rev-parse", "HEAD") == base
    assert b"tf2_geometry_msgs.hpp" in source.read_bytes()
    assert "Target build verification is pending" in report.read_text()
    assert "Release evidence" in report.read_text()
    assert main(["patch", "undo", str(workspace), receipt["undo_token"], "--json"]) == 0
    assert source.read_bytes() == original and not report.exists()


def test_migration_report_keeps_saved_build_evidence_separate(tmp_path, capsys):
    log = tmp_path / "build.log"
    log.write_text(
        "Starting >>> build_probe\n"
        "--- stderr: build_probe\n"
        "src/build_probe/src/main.cpp:4:10: error: missing <header>\n"
        "---\n"
        "Failed <<< build_probe [0.10s, exited with code 2]\n"
        "Summary: 0 packages finished [0.11s]\n"
        "  1 package failed: build_probe\n"
        "  1 package not processed\n"
    )
    command = [
        "migrate",
        str(FIXTURES.parent / "ws_build_log"),
        "--from",
        "humble",
        "--to",
        "jazzy",
    ]
    assert main([*command, "--json"]) == 0
    assert "build_log" not in json.loads(capsys.readouterr().out)
    assert main([*command, "--build-log", str(log), "--json"]) == 0
    build = json.loads(capsys.readouterr().out)["build_log"]
    assert build["packages"][0]["exit_code"] == 2
    assert build["summary"]["failed"] == ["build_probe"]
    assert build["diagnostics"][0]["source"] == {
        "path": "src/build_probe/src/main.cpp",
        "line": 4,
        "column": 10,
    }
    assert main([*command, "--build-log", str(log)]) == 0
    report = capsys.readouterr().out
    assert "Target build verification is pending" in report
    assert "Packages not processed · 1." in report
    assert "`src/build_probe/src/main.cpp:4:10` · missing &lt;header&gt;" in report
    log.write_text("Starting >>> build_probe\n")
    assert main([*command, "--build-log", str(log)]) == 0
    assert "no observed completion summary" in capsys.readouterr().out
    assert main([*command, "--build-log", str(log), "--prepare"]) == 2


def test_generate_previews_applies_and_undoes_a_local_prompt(tmp_path, capsys) -> None:
    prompt = "Create a Python node called sample_probe in /lab with a 250 ms heartbeat period."
    command = ["generate", prompt, "--workspace", str(tmp_path), "--json"]
    assert main(command) == 0
    preview = json.loads(capsys.readouterr().out)
    assert not list(tmp_path.iterdir())
    assert "/lab/sample_probe" in preview["diff"]
    assert "period_ms: 250" in preview["diff"]
    assert main([*command, "--approve", preview["digest"]]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert (tmp_path / "src/sample_probe/package.xml").is_file()
    assert main(["patch", "undo", str(tmp_path), applied["undo_token"], "--json"]) == 0
    assert not (tmp_path / "src/sample_probe").exists()
    rejected = command.copy()
    rejected[1] = (
        "Create a Python node called unsafe_probe with arbitrary custom logic."
    )
    assert main(rejected) == 2
    assert not (tmp_path / "src/unsafe_probe").exists()


def test_generate_keeps_workspace_unchanged_after_failed_verification(
    tmp_path, capsys, monkeypatch
) -> None:
    from lens_workspace.scaffold_verify import ScaffoldVerification

    def fail(spec, distro):
        return ScaffoldVerification(
            distro,
            "sha256:example",
            spec.package_name,
            ("lint",),
            False,
            "failed build",
        )

    monkeypatch.setattr("lens_workspace.scaffold_verify.verify_scaffold", fail)
    command = [
        "generate",
        "Create a Python node named test_verify.",
        "--workspace",
        str(tmp_path),
        "--json",
    ]
    assert main(command) == 0
    digest = json.loads(capsys.readouterr().out)["digest"]
    assert main([*command, "--verify", "jazzy", "--approve", digest]) == 1
    failed = json.loads(capsys.readouterr().out)
    assert failed["digest"] == digest
    assert failed["verification"]["passed"] is False
    assert not list(tmp_path.iterdir())


def test_authoring_uses_workspace_language_only_when_the_prompt_omits_it(capsys):
    root = str(FIXTURES.parent / "ws_faults")
    options = ["--workspace", root, "--json"]
    assert main(["workspace", "conventions", root]) == 0
    conventions = json.loads(capsys.readouterr().out)
    assert conventions["scaffold_language"] == "cpp"
    assert conventions["cpp_sources"]
    assert main(["scaffold", "service_server", "convention_sample", *options]) == 0
    inferred = json.loads(capsys.readouterr().out)
    assert "src/convention_sample/src/convention_sample.cpp" in {
        item["path"] for item in inferred["files"]
    }
    assert (
        main(
            [
                "generate",
                "Create a Python service server named convention_sample.",
                *options,
            ]
        )
        == 0
    )
    explicit = json.loads(capsys.readouterr().out)
    assert "src/convention_sample/setup.py" in {
        item["path"] for item in explicit["files"]
    }


def test_offline_diagnosis_uses_recorded_evidence_and_exit_status(capsys) -> None:
    assert (
        main(
            [
                "doctor",
                "--snapshot",
                str(FIXTURES / "jazzy-fastrtps-qos_001.json"),
                "--json",
            ]
        )
        == 1
    )
    report = json.loads(capsys.readouterr().out)
    assert "QOS-001" in {finding["rule_id"] for finding in report["findings"]}
    assert report["categories"]["qos"] < 100
    assert report["observer_budget"] == {
        "max_cpu_percent": 5.0,
        "max_memory_bytes": 150_000_000,
        "max_bandwidth_bytes_s": 20_000_000,
    }
    assert (
        main(
            [
                "doctor",
                "--snapshot",
                str(FIXTURES / "jazzy-fastrtps-healthy.json"),
                "--format",
                "sarif",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["version"] == "2.1.0"


def test_workspace_deprecation_findings_use_an_explicit_catalogue_pair(capsys):
    root = FIXTURES.parent / "ws_api_deprecation"
    command = ["workspace", "diagnose", str(root)]
    assert main(command) == 0
    assert not json.loads(capsys.readouterr().out)["diagnostics"]
    assert main([*command, "--from", "humble", "--to", "jazzy"]) == 0
    [entry] = json.loads(capsys.readouterr().out)["diagnostics"]
    assert entry["code"] == "DEP-012" and entry["severity"] == "info"
    assert entry["path"] == "api_deprecation_fixture/src/legacy.cpp"
    assert entry["line"] == 1 and entry["col"] == 10
    assert (
        "HJ-TF2-HEADERS" in entry["detail"]
        and "https://github.com/ros2/" in entry["detail"]
    )
    assert not entry["repair"]
    assert main([*command, "--from", "humble"]) == 2


def test_workspace_rosdep_requires_opt_in_and_reports_tool_absence(
    capsys, monkeypatch, tmp_path
):
    root = FIXTURES.parent / "ws_rosdep"
    command = ["workspace", "diagnose", str(root)]
    monkeypatch.setenv("PATH", str(tmp_path))
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out) == {"diagnostics": [], "issues": []}
    assert main([*command, "--rosdep-distro", "jazzy"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["diagnostics"] == []
    assert [issue["code"] for issue in report["issues"]] == ["rosdep_unavailable"]
    assert main(["workspace", "scan", str(root), "--rosdep-distro", "jazzy"]) == 2


def test_remote_stream_requires_secure_origin() -> None:
    assert (
        endpoint("http://127.0.0.1:7777", "/ws/agent", websocket=True)
        == "ws://127.0.0.1:7777/ws/agent"
    )
    assert (
        endpoint("https://example.com", "/ws/agent", websocket=True)
        == "wss://example.com/ws/agent"
    )
    with pytest.raises(ValueError):
        endpoint("http://example.com", "/ws/agent", websocket=True)
    with pytest.raises(ValueError):
        endpoint("https://alice:secret@example.com", "/ws/agent", websocket=True)


def test_mcp_announces_read_only_validated_tools() -> None:
    service = create_mcp(Api())
    tools = {tool.name: tool for tool in asyncio.run(service.list_tools())}
    assert len(tools) == 18
    assert tools["lens_search_code_graph"].inputSchema["required"] == ["name"]
    assert (
        tools["lens_search_code_graph"].inputSchema["properties"]["limit"]["maximum"]
        == 100
    )
    assert set(tools["lens_bag_query"].inputSchema["required"]) == {
        "bag_id",
        "aggregation",
        "topic",
    }
    assert set(tools["lens_tf_lookup_check"].inputSchema["required"]) == {
        "source_frame",
        "target_frame",
    }
    assert all(
        tool.annotations and tool.annotations.readOnlyHint for tool in tools.values()
    )


def test_mcp_stdio_handshake() -> None:
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def handshake() -> None:
        parameters = StdioServerParameters(
            command=sys.executable, args=["-m", "lens_cli.main", "mcp"]
        )
        async with (
            stdio_client(parameters) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            result = await session.list_tools()
            assert len(result.tools) == 18

    asyncio.run(asyncio.wait_for(handshake(), timeout=10))


def test_mcp_http_handshake_checks_loopback_host_and_origin() -> None:
    from fastapi.testclient import TestClient
    from mcp.types import LATEST_PROTOCOL_VERSION

    app = create_mcp(Api()).streamable_http_app()
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": LATEST_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "fixture", "version": "1"},
        },
    }
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        host = client.post(
            "/mcp", json=initialize, headers={**headers, "Host": "untrusted.invalid"}
        )
        assert host.status_code == 421
        assert "mcp-session-id" not in host.headers
        origin = client.post(
            "/mcp",
            json=initialize,
            headers={**headers, "Origin": "https://untrusted.invalid"},
        )
        assert origin.status_code == 403
        assert "mcp-session-id" not in origin.headers
        connected = client.post("/mcp", json=initialize, headers=headers)
        assert connected.status_code == 200
        assert connected.headers["mcp-session-id"]
        response = next(
            line.removeprefix("data: ")
            for line in connected.text.splitlines()
            if line.startswith("data: ")
        )
        assert json.loads(response)["result"]["serverInfo"]["name"] == "RosLens"


def test_mcp_workspace_tools_return_scoped_source_evidence(monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from lens_cli.connection import load_snapshot
    from lens_server.app import create_app
    from lens_server.workspace import WorkspaceService

    snapshot = load_snapshot(FIXTURES / "jazzy-fastrtps-qos_001.json")
    workspace = WorkspaceService(FIXTURES.parent / "ws_faults")
    api = Api()
    with TestClient(create_app(snapshot=snapshot, workspace=workspace)) as client:

        def request(path, *, source=None):
            params = {"source": source} if source is not None else {}
            return client.get(f"/api/v1{path}", params=params).raise_for_status().json()

        monkeypatch.setattr(api, "request", request)
        mcp = create_mcp(api, source=snapshot.source_id)

        async def call():
            _, search = await mcp.call_tool(
                "lens_search_code_graph",
                {"name": "/fixture_qos", "kind": "publisher", "limit": 1},
            )
            _, comparison = await mcp.call_tool("lens_graph_diff", {})
            return search, comparison

        search, comparison = asyncio.run(call())
    assert search["total"] == 1
    [location] = search["matches"]
    assert (location["file"], location["line"]) == ("QOS-001/fault.cpp", 13)
    assert "name_expr" not in location
    assert comparison["source"] == snapshot.source_id
    assert "/fixture_qos_publisher" in comparison["matched_nodes"]


def test_mcp_stdio_proposes_the_anchored_manifest_patch_without_applying_it(tmp_path):
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    workspace = tmp_path / "workspace"
    copytree(FIXTURES.parent / "ws_dep_checks", workspace)
    manifest = workspace / "broken_interfaces/package.xml"
    original = manifest.read_bytes()

    async def call():
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "lens_cli.main", "mcp", "--workspace-root", str(workspace)],
        )
        async with (
            stdio_client(parameters) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert len(tools.tools) == 19
            tool = next(
                item for item in tools.tools if item.name == "lens_propose_patch"
            )
            assert tool.annotations and tool.annotations.readOnlyHint
            response = await session.call_tool(
                tool.name,
                {
                    "code": "DEP-004",
                    "file": "broken_interfaces/CMakeLists.txt",
                    "line": 4,
                    "col": 1,
                },
            )
            assert not response.isError
            assert response.structuredContent is not None
            assert response.structuredContent["files"] == [
                "broken_interfaces/package.xml"
            ]
            assert (
                "<build_depend>healthy_interfaces</build_depend>"
                in response.structuredContent["diff"]
            )

    asyncio.run(asyncio.wait_for(call(), timeout=10))
    assert manifest.read_bytes() == original


def test_mcp_bag_query_uses_session_id_and_exact_bounds(monkeypatch) -> None:
    calls = []
    api = Api()

    def record(path, **options):
        calls.append((path, options))
        return {"id": "bag_query_1"}

    monkeypatch.setattr(api, "request", record)
    bag_id = "a" * 64
    service = create_mcp(api)
    arguments = {
        "bag_id": bag_id,
        "aggregation": "first",
        "topic": "/reading",
        "start_ns": "1700000000000000001",
    }
    asyncio.run(service.call_tool("lens_bag_query", arguments))
    assert calls == [
        (
            f"/bags/{bag_id}/query",
            {
                "query": {
                    key: value for key, value in arguments.items() if key != "bag_id"
                }
            },
        )
    ]


def test_scaffold_preview_has_no_writes_and_apply_requires_matching_digest(
    tmp_path, capsys
) -> None:
    arguments = ["scaffold", "node_py", "fixture_pkg", "--workspace", str(tmp_path)]
    assert main([*arguments, "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert not list(tmp_path.iterdir())
    assert main([*arguments, "--approve", "wrong-digest"]) == 2
    assert not list(tmp_path.iterdir())
    capsys.readouterr()
    assert main([*arguments, "--approve", preview["digest"]]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert (tmp_path / "src" / "fixture_pkg" / "package.xml").is_file()
    assert main(["patch", "undo", str(tmp_path), applied["undo_token"]]) == 0
    assert not (tmp_path / "src" / "fixture_pkg").exists()


def test_mcp_rule_and_kb_results_match_rest_with_evidence(monkeypatch):
    from fastapi.testclient import TestClient
    from lens_cli.connection import load_snapshot
    from lens_server.app import create_app

    snapshot = load_snapshot(FIXTURES / "jazzy-fastrtps-qos_001.json")
    api = Api()
    with TestClient(create_app(snapshot)) as client:

        def request(path, *, method, body, source=None):
            assert method == "POST"
            params = {"source": source} if source else {}
            return (
                client.post("/api/v1" + path, json=body, params=params)
                .raise_for_status()
                .json()
            )

        monkeypatch.setattr(api, "request", request)
        mcp = create_mcp(api, source=snapshot.source_id)

        async def call():
            _, result = await mcp.call_tool("lens_run_rule", {"rule_id": "QOS-001"})
            assert result["items"][0]["evidence_ids"]
            args = {"query": "topic", "distro": "jazzy"}
            content, first = await mcp.call_tool("lens_kb_search", args)
            assert len(content[0].text.encode()) <= 8192
            assert first == request("/kb/search", method="POST", body=args)
            assert first["truncated"] and first["next_cursor"]
            _, second = await mcp.call_tool(
                "lens_kb_search", {**args, "cursor": first["next_cursor"]}
            )
            assert second["items"] and second["evidence_id"] != first["evidence_id"]

        asyncio.run(call())


def test_mcp_graph_diff_preserves_timer_measurements_without_recursive_schema(
    monkeypatch,
):
    from lens_cli.connection import load_snapshot
    from lens_core.rules import evaluate_snapshot

    snapshot = load_snapshot(FIXTURES / "jazzy-fastrtps-qos_001.json")
    [finding] = evaluate_snapshot(snapshot)
    finding.rule_id = "PERF-003"
    payload = {
        "period_s": 0.05,
        "expected_hz": 20.0,
        "measured_hz": 8.4,
        "rate_fraction_limit": 0.8,
        "window_s": 10,
        "message_count": 84,
    }
    finding.evidence[0].payload = payload
    result = {
        "source": snapshot.source_id,
        "matched_nodes": [],
        "code_only": [],
        "runtime_only": [],
        "mismatches": [],
        "ambiguous": [],
        "rate_findings": [finding.model_dump(mode="json")],
    }
    api = Api()
    monkeypatch.setattr(api, "request", lambda *args, **kwargs: result)
    service = create_mcp(api)

    async def graph_diff():
        tools = await service.list_tools()
        schema = next(
            item.outputSchema for item in tools if item.name == "lens_graph_diff"
        )
        assert "JsonValue" not in schema["$defs"]
        _, comparison = await service.call_tool("lens_graph_diff", {})
        [observed] = comparison["rate_findings"]
        assert observed["evidence"][0]["payload"] == payload
        assert isinstance(observed["evidence"][0]["payload"]["message_count"], int)

    asyncio.run(graph_diff())
