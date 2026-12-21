import json
from pathlib import Path
from shutil import copytree

import lens_cli.providers as providers
from lens_cli.main import main
from lens_server.anthropic import AnthropicProvider

ROOT = Path(__file__).resolve().parents[3]


def test_provider_prioritizes_known_fixes_and_migration_residuals_without_writes(
    tmp_path, monkeypatch, capsys
):
    workspace = tmp_path / "workspace"
    copytree(ROOT / "fixtures/ws_dep_checks", workspace)
    launch = workspace / "broken_interfaces" / "launch"
    launch.mkdir()
    (launch / "legacy.launch.py").write_text(
        "from ament_index_python.packages import get_package_share_directory\n"
        "workspace = get_package_share_directory('gazebo_ros')\n"
    )
    before = {
        path.relative_to(workspace): path.read_bytes()
        for path in workspace.rglob("*")
        if path.is_file()
    }
    model = {
        "model": "claude-fixture",
        "input_usd_per_million": 1,
        "output_usd_per_million": 1,
    }
    config = tmp_path / "model.json"
    config.write_text(json.dumps({"ask": model, "explain": model}))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setattr(providers.sys.stdin, "isatty", lambda: True)
    audited = []

    def transport(request, _timeout):
        assert (
            b"broken_interfaces" not in request.data
            and b"legacy.launch" not in request.data
        )
        body = json.loads(request.data)
        facts = json.loads(body["messages"][0]["content"])
        ref = len(facts) - 1
        audited.append(facts)
        return json.dumps(
            {
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "submit_ranking",
                        "input": {"refs": [ref]},
                    }
                ],
                "usage": {"input_tokens": 30, "output_tokens": 5},
            }
        ).encode()

    def adapter(config, *, review):
        return AnthropicProvider(config, review=review, transport=transport)

    monkeypatch.setattr(providers, "review_terminal", lambda _: True)
    monkeypatch.setattr(providers, "AnthropicProvider", adapter)
    flags = [
        "--anthropic-config",
        str(config),
        "--provider-cap-microusd",
        "1000000",
        "--provider-audit",
    ]
    assert (
        main(["workspace", "fix", str(workspace), *flags, str(tmp_path / "fix.log")])
        == 0
    )
    preview = json.loads(capsys.readouterr().out)
    assert preview["mode"] == "provider" and preview["diagnostic"]["code"] == "DEP-006"
    assert "rosidl_default_runtime" in preview["diff"]
    assert (
        main(
            [
                "migrate",
                str(workspace),
                "--from",
                "humble",
                "--to",
                "jazzy",
                "--json",
                *flags,
                str(tmp_path / "migrate.log"),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    [residual] = report["provider_priority"]
    assert residual["rule_id"] == "HJ-GAZEBO-LAUNCH"
    assert residual in report["findings"]
    assert len(audited) == 2 and all(item["ref"] >= 0 for item in audited[0])
    assert before == {
        path.relative_to(workspace): path.read_bytes()
        for path in workspace.rglob("*")
        if path.is_file()
    }
