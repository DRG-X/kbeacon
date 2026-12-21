"""The reviewed provider can rank report facts without controlling the gate."""

import json

import lens_cli.providers as providers
from lens_ci.models import RunReport, ScenarioRun, TopicMetrics
from lens_cli.main import main
from lens_server.anthropic import AnthropicProvider


def test_reviewed_digest_preserves_offline_gate_and_keeps_entity_names_local(
    tmp_path, monkeypatch, capsys
):
    baseline, current, config, audit = (
        tmp_path / name
        for name in ("baseline.json", "current.json", "models.json", "audit")
    )
    for path, hz in ((baseline, 10), (current, 8)):
        run = ScenarioRun(run_id=path.stem, topics={"/sensitive": TopicMetrics(hz=hz)})
        path.write_text(RunReport(runs=[run]).model_dump_json())
    model = {
        "model": "claude-fixture",
        "input_usd_per_million": 1,
        "output_usd_per_million": 1,
    }
    config.write_text(json.dumps({"ask": model, "explain": model}))
    command = [
        "ci",
        "compare",
        str(baseline),
        str(current),
        "--anthropic-config",
        str(config),
        "--provider-audit",
        str(audit),
        "--provider-cap-microusd",
    ]
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setattr(providers.sys.stdin, "isatty", lambda: True)
    reviewed = []
    transmitted = []

    def review(wire):
        reviewed.append(wire)
        return True

    def transport(request, timeout):
        transmitted.append(request.data)
        assert timeout > 0
        assert request.data == reviewed[-1]
        assert b"/sensitive" not in request.data
        body = json.loads(request.data)
        assert body["tool_choice"]["name"] == "submit_ranking"
        [fact] = json.loads(body["messages"][0]["content"])
        assert fact["values"] == [10, 15, 8]
        return json.dumps(
            {
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "submit_ranking",
                        "input": {"refs": [0]},
                    }
                ],
                "usage": {"input_tokens": 110, "output_tokens": 10},
            }
        ).encode()

    def provider(config, *, review):
        return AnthropicProvider(config, review=review, transport=transport)

    monkeypatch.setattr(providers, "review_terminal", review)
    monkeypatch.setattr(providers, "AnthropicProvider", provider)
    assert main([*command, "0"]) == 1
    assert not transmitted and not audit.exists()
    assert "/sensitive" in capsys.readouterr().out
    assert main([*command, "1000000"]) == 1
    assert len(transmitted) == 1
    result = capsys.readouterr().out
    assert "/sensitive" in result and "AI-selected evidence" in result
    records = [json.loads(line) for line in audit.read_text().splitlines()]
    assert [row["status"] for row in records] == ["approved", "complete"]
    assert records[1]["usage"]["cost_microusd"] == 120
    assert audit.stat().st_mode & 0o777 == 0o600
