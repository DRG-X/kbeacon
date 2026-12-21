import json

import lens_cli.providers as providers
import pytest
from lens_cli.main import main
from lens_server.anthropic import AnthropicProvider
from lens_workspace import scaffold_verify


@pytest.mark.parametrize(
    ("template", "filename", "cycle"),
    [
        ("node_py", "typed_probe/typed_probe.py", "self._heartbeat_tick % 3 + 1"),
        ("node_cpp", "src/typed_probe.cpp", "heartbeat_tick_ % 3 + 1"),
    ],
)
def test_reviewed_generation_can_repair_typed_options_and_apply_saved_bytes(
    tmp_path, monkeypatch, capsys, template, filename, cycle
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setattr(providers.sys.stdin, "isatty", lambda: True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    plan = tmp_path / "plan.json"
    audit = tmp_path / "audit.jsonl"
    config = tmp_path / "model.json"
    route = {
        "model": "claude-fixture",
        "input_usd_per_million": 1,
        "output_usd_per_million": 1,
    }
    config.write_text(json.dumps({"ask": route, "explain": route}))
    approvals = []
    requests = []

    def approve(data):
        approvals.append(data)
        return True

    def transport(request, timeout):
        assert request.data == approvals[-1]
        assert str(workspace).encode() not in request.data
        assert b"private verification log" not in request.data
        body = json.loads(request.data)
        assert body["tool_choice"]["name"] == "submit_scaffold"
        requests.append(json.loads(body["messages"][0]["content"]))
        assert (
            "heartbeat_cycle_length" in body["tools"][0]["input_schema"]["properties"]
        )
        options = {
            "template": template,
            "package_name": "typed_probe",
            "heartbeat_cycle_length": 3,
        }
        if len(requests) == 1:
            options["callback_source"] = "untrusted source"
        elif template == "node_py":
            options["heartbeat_text"] = (
                "Long status output" if len(requests) == 2 else "Ready"
            )
        return json.dumps(
            {
                "stop_reason": "tool_use",
                "content": [
                    {"type": "tool_use", "name": "submit_scaffold", "input": options}
                ],
                "usage": {"input_tokens": 100, "output_tokens": 10},
            }
        ).encode()

    def adapter(config, *, review):
        return AnthropicProvider(config, review=review, transport=transport)

    def verify(spec, distro):
        assert spec.package_name == "typed_probe"
        assert spec.heartbeat_cycle_length == 3
        assert distro == "jazzy"
        if spec.heartbeat_text == "Long status output":
            return scaffold_verify.ScaffoldVerification(
                distro,
                "fixture-image",
                spec.package_name,
                (),
                False,
                "private verification log\n1     E501 line too long (109 > 99 characters)",
            )
        return scaffold_verify.ScaffoldVerification(
            distro,
            "fixture-image",
            spec.package_name,
            ("lint", "build", "test", "smoke", "doctor"),
            True,
            "",
        )

    monkeypatch.setattr(providers, "review_terminal", approve)
    monkeypatch.setattr(providers, "AnthropicProvider", adapter)
    monkeypatch.setattr(scaffold_verify, "verify_scaffold", verify)
    command = [
        "generate",
        "Create a numbered status heartbeat that wraps after 3 ticks.",
        "--workspace",
        str(workspace),
        "--verify",
        "jazzy",
        "--anthropic-config",
        str(config),
        "--provider-cap-microusd",
        "1000000",
        "--provider-audit",
        str(audit),
        "--provider-plan",
        str(plan),
        "--json",
    ]
    assert main(command) == 0
    assert requests[1]["correction"] == "invalid_proposal"
    if template == "node_py":
        assert requests[2]["correction"] == "failed_verification"
        assert requests[2]["lint_issue"] == "E501"
        assert requests[2]["completed_checks"] == []
        assert len(requests) == len(approvals) == 3
    else:
        assert len(requests) == len(approvals) == 2
    assert not list(workspace.iterdir())
    result = json.loads(capsys.readouterr().out)
    assert {item["path"] for item in result["files"]} == set(
        json.loads(plan.read_text())
    )
    assert (
        main(
            [
                "patch",
                "apply",
                str(workspace),
                str(plan),
                "--approve",
                result["digest"],
                "--json",
            ]
        )
        == 0
    )
    applied = json.loads(capsys.readouterr().out)
    package = workspace / "src/typed_probe"
    assert (package / "package.xml").is_file()
    rendered = (package / filename).read_text()
    assert rendered == json.loads(plan.read_text())[f"src/typed_probe/{filename}"]
    region = rendered.split("TODO(lens): cyclic heartbeat payload")[1]
    assert cycle in region.split("END TODO(lens)")[0]
    assert "publish" not in region.split("END TODO(lens)")[0]
    assert main(["patch", "undo", str(workspace), applied["undo_token"]]) == 0
    assert not (package / "package.xml").exists()
    assert not (package / filename).exists()
