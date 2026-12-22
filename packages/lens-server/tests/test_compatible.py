"""Exercise the experimental adapter with synthetic tool calls only."""

import json
from pathlib import Path

import pytest
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.compatible import CompatibleConfig, CompatibleProvider
from lens_server.copilot import Copilot, CopilotRequest, ProviderBudget
from lens_server.provider_budget import DailySpendLedger

CONFIG = dict(
    provider="openai",
    model="test/model",
    base_url="https://api.openai.com/v1",
    input_usd_per_million="1",
    output_usd_per_million="2",
    daily_cap_microusd=1000000,
)


def answer(tmp_path, transport, review, **changes):
    cfg = CompatibleConfig.model_validate({**CONFIG, **changes})
    ledger = DailySpendLedger(tmp_path / "ledger.db", cfg.daily_cap_microusd)
    adapter = CompatibleProvider(cfg, review=review, transport=transport, ledger=ledger)
    assistant = Copilot(
        adapter, budget=ProviderBudget(session_microusd=1000000, daily_microusd=1000000)
    )
    snapshot = Snapshot.model_validate_json(
        (
            Path(__file__).resolve().parents[3]
            / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
        ).read_bytes()
    )
    reply = assistant.answer(
        CopilotRequest(
            question="Explain QOS-001 on /fixture_qos", mode="explain", local_only=False
        ),
        snapshot,
        evaluate_snapshot(snapshot),
    )
    return reply, ledger.daily_usage()[0]


def test_grounded_turns_use_reviewed_wire_and_daily_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    reviewed = []

    def review(wire):
        reviewed.append(wire)
        return True

    def transport(req, timeout):
        assert req.full_url == "https://api.openai.com/v1/chat/completions"
        assert req.get_header("Authorization") == "Bearer fixture-only"
        assert req.data == reviewed[-1]
        assert b"fixture-only" not in req.data and b"/fixture_qos" not in req.data
        if len(reviewed) == 1:
            name, args = "get_evidence", {"finding_ref": "f1"}
        else:
            message = json.loads(req.data)["messages"][-1]
            assert message["role"] == "tool" and message["tool_call_id"] == "call_1"
            assert json.loads(message["content"])["untrusted_data"]
            name, args = (
                "submit_answer",
                {"selections": [{"finding_ref": "f1", "evidence_refs": ["f1e1"]}]},
            )
        call = {
            "type": "function",
            "id": f"call_{len(reviewed)}",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        return json.dumps(
            {
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
                "choices": [{"message": {"tool_calls": [call]}}],
            }
        ).encode()

    reply, usage = answer(tmp_path, transport, review)
    assert (
        reply.mode == "provider" and usage == 240 and reply.usage.cost_microusd == 240
    )


@pytest.mark.parametrize("daily,reason", [(1, "budget"), (1000000, "review_denied")])
def test_denial_and_cap_do_not_send(tmp_path, daily, reason):
    reply, usage = answer(
        tmp_path,
        lambda *_: pytest.fail("unexpected transport"),
        lambda _: False,
        base_url="http://127.0.0.1:11434/v1",
        daily_cap_microusd=daily,
    )
    assert reply.fallback_reason == reason and usage == 0


def test_local_server_omits_key_and_malformed_reply_keeps_charge(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")

    def transport(req, timeout):
        assert req.get_header("Authorization") is None
        return b"{}"

    reply, usage = answer(
        tmp_path, transport, lambda _: True, base_url="http://127.0.0.1:11434/v1"
    )
    assert reply.mode == "local" and usage > 0


@pytest.mark.parametrize(
    "base",
    [
        "http://example.org/v1",
        "https://api.openai.com@evil.example/v1",
        "http://127.0.0.1:9090/v1?key=secret",
        "https://example.org/v1",
    ],
)
def test_refuse_untrusted_origin(base):
    with pytest.raises(ValueError):
        CompatibleConfig.model_validate({**CONFIG, "base_url": base})


def test_openrouter_requires_matching_destination(monkeypatch):
    cfg = CompatibleConfig.model_validate(
        {**CONFIG, "base_url": "https://openrouter.ai/api/v1"}
    )
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    with pytest.raises(ValueError, match="OPENAI_BASE_URL"):
        cfg.key()
    monkeypatch.setenv("OPENAI_BASE_URL", cfg.base_url)
    assert cfg.key() == "fixture-only"
