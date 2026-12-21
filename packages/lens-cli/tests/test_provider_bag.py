import json
import subprocess
import sys
from pathlib import Path

import lens_cli.providers as providers
from lens_cli.main import main
from lens_server.anthropic import AnthropicProvider

GENERATOR = Path(__file__).resolve().parents[3] / "fixtures/bags/generate.py"


def test_provider_bag_question_executes_the_local_measurement(
    tmp_path, monkeypatch, capsys
):
    recordings = tmp_path / "recordings"
    subprocess.run([sys.executable, str(GENERATOR), str(recordings)], check=True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setattr(providers.sys.stdin, "isatty", lambda: True)
    config = tmp_path / "models.json"
    model = {
        "model": "claude-fixture",
        "input_usd_per_million": 1,
        "output_usd_per_million": 1,
    }
    config.write_text(json.dumps({"ask": model, "explain": model}))
    calls = []

    def transport(request, _timeout):
        assert b"/status" not in request.data
        assert str(recordings).encode() not in request.data
        body = json.loads(request.data)
        calls.append(body)
        assert body["tool_choice"]["name"] == "submit_metric"
        assert "[selected signal]" in body["messages"][0]["content"]
        return json.dumps(
            {
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "submit_metric",
                        "input": {"metric": "count"},
                    }
                ],
                "usage": {"input_tokens": 30, "output_tokens": 5},
            }
        ).encode()

    def adapter(config, *, review):
        return AnthropicProvider(config, review=review, transport=transport)

    monkeypatch.setattr(providers, "review_terminal", lambda _: True)
    monkeypatch.setattr(providers, "AnthropicProvider", adapter)
    command = ["bag", "ask", str(recordings / "sample.mcap")]
    options = ["--cache", str(tmp_path / "cache")]
    opt_in = [
        "--anthropic-config",
        str(config),
        "--provider-cap-microusd",
        "1000000",
        "--provider-audit",
        str(tmp_path / "audit.jsonl"),
    ]
    assert main([*command, "How many messages on /status?", *options]) == 0
    expected = json.loads(capsys.readouterr().out)
    assert main([*command, "Why did /status stop?", *options, *opt_in]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "unsupported"
    assert not calls
    assert main([*command, "Give me the tally of /status", *options, *opt_in]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "answered"
    assert result["answer"] == expected["answer"]
    assert result["evidence"] == expected["evidence"]
    assert result["tool_calls"] == ["provider_intent", "bag_query"]
    assert len(calls) == 1
