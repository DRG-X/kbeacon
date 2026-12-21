"""Exercise the dashboard provider without network access or real credentials."""

import json
import stat
import sys

from fastapi.testclient import TestClient
from lens_cli import providers
from lens_cli.main import parser
from lens_core.models import Snapshot
from lens_server.anthropic import AnthropicConfig, AnthropicProvider
from lens_server.app import create_app
from lens_server.provider_budget import DailySpendLedger

ORIGIN = "http://127.0.0.1"
URL = "/api/v1/ai/answer"
METER = "/api/v1/ai/meter"
QUESTION = {"question": "Why QOS-001?", "local_only": False}


def _configured_dashboard(tmp_path, monkeypatch, *, cap=None, approval=True, turns=8):
    price = {
        "model": "claude-mock",
        "input_usd_per_million": "1",
        "output_usd_per_million": "1",
    }
    config = AnthropicConfig.model_validate(
        {
            "ask": price,
            "explain": price,
            "investigate": {**price, "model": "claude-mock-investigate"},
        }
    )
    limit = AnthropicProvider(config, review=lambda _: False).maximum_turn_cost_microusd
    config_path = tmp_path / "models.json"
    config_path.write_text(
        config.model_copy(
            update={"daily_cap_microusd": limit * turns}
        ).model_dump_json()
    )
    audit = tmp_path / "audit.jsonl"
    args = parser().parse_args(
        [
            "server",
            "--anthropic-config",
            str(config_path),
            "--provider-cap-microusd",
            str(limit * turns if cap is None else cap),
            "--provider-audit",
            str(audit),
        ]
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    reviewed = []
    sent = []

    def review(body, *, timeout_s):
        assert timeout_s == 60
        reviewed.append(body.decode("ascii"))
        return approval

    def transport(request, _timeout):
        assert request.data.decode("ascii") == reviewed[-1]
        assert request.get_header("X-api-key") == "fixture-only"
        sent.append(request.data)
        return json.dumps(
            {
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 24, "output_tokens": 7},
                "content": [
                    {
                        "type": "tool_use",
                        "id": "fixture",
                        "name": "submit_answer",
                        "input": {"selections": []},
                    }
                ],
            }
        ).encode()

    def provider(config, **kwargs):
        return AnthropicProvider(config, transport=transport, **kwargs)

    monkeypatch.setattr(providers, "review_terminal", review)
    monkeypatch.setattr(providers, "AnthropicProvider", provider)
    return args, audit, reviewed, sent, limit


def _application(dashboard=None):
    from pathlib import Path

    fixture = (
        Path(__file__).resolve().parents[3]
        / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
    )
    return create_app(
        Snapshot.model_validate_json(fixture.read_bytes()), reviewed_dashboard=dashboard
    )


def _client(dashboard, *, address="127.0.0.1"):
    return TestClient(_application(dashboard), base_url=ORIGIN, client=(address, 3238))


def test_dashboard_is_local_by_default():
    with _client(None) as client:
        response = client.get(METER)
        assert response.json() is None
        assert response.headers["cache-control"] == "no-store"
        assert client.post(URL, json=QUESTION).json()["usage"]["provider_calls"] == 0


def test_dashboard_exact_review_shares_daily_meter(tmp_path, monkeypatch):
    args, audit, reviewed, sent, limit = _configured_dashboard(tmp_path, monkeypatch)
    with providers.dashboard_provider(args) as dashboard, _client(dashboard) as client:
        assert client.post(URL, json=QUESTION).status_code == 403
        assert (
            client.post(
                URL, json=QUESTION, headers={"Origin": "https://other.example"}
            ).status_code
            == 403
        )
        assert not reviewed
        assert not sent
        answer = client.post(URL, json=QUESTION, headers={"Origin": ORIGIN})
        assert answer.status_code == 200
        assert answer.headers["cache-control"] == "no-store"
        assert answer.headers["x-frame-options"] == "DENY"
        assert answer.json()["usage"]["cost_microusd"] == 31
        assert len(reviewed) == len(sent) == 1
        assert client.get(METER).json() == {
            "session_reserved_microusd": limit,
            "session_cap_microusd": limit * 8,
            "daily_usage_microusd": 31,
            "daily_cap_microusd": limit * 8,
        }
        assert DailySpendLedger.for_user(limit * 8).daily_usage() == (31, limit * 8)
        # The next Ask cannot fit its entire eight-turn estimate.
        stopped = client.post(URL, json=QUESTION, headers={"Origin": ORIGIN})
        assert stopped.json()["fallback_reason"] == "budget"
        assert len(reviewed) == len(sent) == 1
    entries = [json.loads(line) for line in audit.read_text().splitlines()]
    assert entries[0]["request_body"] == reviewed[0]
    assert entries[1]["usage"]["cost_microusd"] == 31
    assert "fixture-only" not in audit.read_text()
    assert stat.S_IMODE(audit.stat().st_mode) == 0o600


def test_shared_ledger_denies_before_terminal_review(tmp_path, monkeypatch):
    args, audit, reviewed, sent, limit = _configured_dashboard(tmp_path, monkeypatch)
    other_process = DailySpendLedger.for_user(limit * 8)
    reservation = other_process.reserve(200)
    other_process.settle(reservation, 31)
    with providers.dashboard_provider(args) as dashboard, _client(dashboard) as client:
        assert client.get(METER).json()["daily_usage_microusd"] == 31
        reply = client.post(URL, json=QUESTION, headers={"Origin": ORIGIN})
        assert reply.json()["fallback_reason"] == "budget"
        assert not reviewed
        assert not sent
    assert not audit.read_text()


def test_dashboard_denial_releases_ledger_and_refuses_remote_clients(
    tmp_path, monkeypatch
):
    args, audit, reviewed, sent, limit = _configured_dashboard(
        tmp_path, monkeypatch, approval=False
    )
    with providers.dashboard_provider(args) as dashboard:
        with _client(dashboard, address="192.0.2.20") as remote:
            assert remote.get(METER).status_code == 403
            assert (
                remote.post(URL, json=QUESTION, headers={"Origin": ORIGIN}).status_code
                == 403
            )
        assert not reviewed
        with _client(dashboard) as local:
            answer = local.post(URL, json=QUESTION, headers={"Origin": ORIGIN})
            assert answer.json()["fallback_reason"] == "review_denied"
            assert len(reviewed) == 1
            assert local.get(METER).json()["session_reserved_microusd"] == 0
            retry = local.post(URL, json=QUESTION, headers={"Origin": ORIGIN})
            assert retry.json()["fallback_reason"] == "review_denied"
            assert len(reviewed) == 2
            assert not sent
    assert DailySpendLedger.for_user(limit * 8).daily_usage() == (0, limit * 8)
    assert not audit.read_text()


def test_investigation_preflights_full_budget_and_routes_to_reviewed_model(
    tmp_path, monkeypatch
):
    request = QUESTION | {"mode": "investigate"}
    args, _, reviewed, sent, limit = _configured_dashboard(
        tmp_path, monkeypatch, turns=14
    )
    with providers.dashboard_provider(args) as dashboard, _client(dashboard) as client:
        response = client.post(URL, json=request, headers={"Origin": ORIGIN})
        assert response.status_code == 200
        assert response.json()["usage"]["provider_calls"] == 1
        assert len(sent) == len(reviewed) == 1
        assert json.loads(sent[0])["model"] == "claude-mock-investigate"
        assert client.get(METER).json()["session_reserved_microusd"] == limit
        stopped = client.post(URL, json=request, headers={"Origin": ORIGIN})
        assert stopped.json()["fallback_reason"] == "budget"
        assert stopped.json()["mode"] == "local"
        assert stopped.json()["tool_trace"][0]["name"] == "get_evidence"
        assert len(sent) == len(reviewed) == 1
