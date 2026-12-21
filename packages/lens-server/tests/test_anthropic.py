"""Verify Anthropic's request and tool envelopes without credentials or network."""

import json
from pathlib import Path

from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.anthropic import ENDPOINT, AnthropicConfig, AnthropicProvider
from lens_server.copilot import Copilot, CopilotRequest, ProviderBudget
from lens_server.explanation_cache import ExplanationCache

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
)
CONFIG = AnthropicConfig.model_validate(
    {
        "ask": {
            "model": "claude-mock-ask",
            "input_usd_per_million": "3",
            "output_usd_per_million": "15",
        },
        "explain": {
            "model": "claude-mock-explain",
            "input_usd_per_million": "5",
            "output_usd_per_million": "25",
        },
    }
)


def _reply(name, arguments):
    return json.dumps(
        {
            "stop_reason": "tool_use",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 10,
                "cache_creation_input_tokens": 60,
                "cache_read_input_tokens": 30,
            },
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_fixture",
                    "name": name,
                    "input": arguments,
                }
            ],
        }
    ).encode()


def _answer(
    adapter,
    *,
    cap=None,
    question="Explain QOS-001 on /fixture_qos",
    mode="explain",
    turns=8,
    cache=None,
    findings=None,
):
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    limit = adapter.maximum_turn_cost_microusd * turns if cap is None else cap
    assistant = Copilot(
        adapter,
        verify_unknowns=True,
        explanation_cache=cache,
        budget=ProviderBudget(
            session_calls=turns, session_microusd=limit, daily_microusd=limit
        ),
    )
    return assistant.answer(
        CopilotRequest(question=question, mode=mode, local_only=False),
        snapshot,
        evaluate_snapshot(snapshot) if findings is None else findings,
    )


def test_reviews_exact_bytes_and_binds_tool_result_and_usage(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    reviewed = []

    def review(wire):
        reviewed.append(wire)
        return True

    def transport(request, timeout):
        assert request.full_url == ENDPOINT
        assert request.get_header("X-api-key") == "fixture-only"
        assert request.get_header("Anthropic-version") == "2023-06-01"
        assert timeout == 12
        assert request.data == reviewed[-1]
        assert b"fixture-only" not in request.data
        assert b"/fixture_qos" not in request.data
        body = json.loads(request.data)
        assert body["model"] == "claude-mock-explain"
        assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
        brief = body["messages"][0]["content"][0]
        assert brief["cache_control"] == {"type": "ephemeral"}
        assert brief == json.loads(reviewed[0])["messages"][0]["content"][0]
        if len(reviewed) == 1:
            return _reply("get_evidence", {"finding_ref": "f1"})
        _, assistant, user = body["messages"]
        assert assistant["content"][0]["id"] == "toolu_fixture"
        assert user["content"][0]["tool_use_id"] == "toolu_fixture"
        assert json.loads(user["content"][0]["content"])["untrusted_data"]
        return _reply(
            "submit_answer",
            {
                "selections": [
                    {
                        "finding_ref": "f1",
                        "evidence_refs": ["f1e1"],
                    }
                ]
            },
        )

    answer = _answer(AnthropicProvider(CONFIG, review=review, transport=transport))
    assert answer.sections[0].rule_id == "QOS-001"
    assert answer.mode == "provider"
    assert answer.usage.provider_calls == len(reviewed) == 2
    assert answer.usage.input_tokens == 380
    assert answer.usage.output_tokens == 20
    assert answer.usage.cache_creation_input_tokens == 120
    assert answer.usage.cache_read_input_tokens == 60
    assert answer.usage.cost_microusd == 2280


def test_explain_cache_rebinds_current_evidence_and_misses_on_changes(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    sent = []

    def transport(request, timeout):
        sent.append(request)
        if len(json.loads(request.data)["messages"]) == 1:
            return _reply("get_evidence", {"finding_ref": "f1"})
        return _reply(
            "submit_answer",
            {"selections": [{"finding_ref": "f1", "evidence_refs": ["f1e1"]}]},
        )

    adapter = AnthropicProvider(CONFIG, review=lambda _: True, transport=transport)
    location = tmp_path / "state" / "explanations.sqlite3"
    namespace = adapter.explanation_cache_namespace()
    first = _answer(adapter, cache=ExplanationCache(location, namespace=namespace))
    assert first.usage.provider_calls == len(sent) == 2
    assert location.stat().st_mode & 0o777 == 0o600
    assert b"/fixture_qos" not in location.read_bytes()
    assert b"fixture-only" not in location.read_bytes()

    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    findings = evaluate_snapshot(snapshot)
    finding = next(item for item in findings if item.rule_id == "QOS-001")
    finding.evidence[0].id = "locally-renamed-id"
    cache = ExplanationCache(location, namespace=namespace)
    cached = _answer(adapter, cap=0, cache=cache, findings=findings)
    assert cached.usage.cached_explanation
    assert cached.usage.provider_calls == cached.usage.cost_microusd == 0
    assert len(sent) == 2
    assert cached.evidence[0].id == "locally-renamed-id"

    finding.evidence[0].payload = {"message_count": 99}
    changed = _answer(adapter, cap=0, cache=cache, findings=findings)
    assert changed.fallback_reason == "budget"
    assert not changed.usage.cached_explanation
    other_model = ExplanationCache(location, namespace=namespace + "another-model")
    assert _answer(adapter, cap=0, cache=other_model).fallback_reason == "budget"


def test_failed_provider_turn_retains_known_cost_or_marks_usage_as_unreported(
    monkeypatch,
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")

    def bad_reply(request, timeout):
        response = json.loads(_reply("get_evidence", {"finding_ref": "f1"}))
        response["content"] = []
        return json.dumps(response).encode()

    adapter = AnthropicProvider(CONFIG, review=lambda _: True, transport=bad_reply)
    invalid = _answer(adapter)
    assert invalid.fallback_reason == "provider_error"
    assert invalid.usage.provider_calls == 1
    assert invalid.usage.cost_microusd == 1140
    assert invalid.usage.unmetered_provider_calls == 0

    def interrupted(request, timeout):
        raise TimeoutError("No usage returned")

    adapter = AnthropicProvider(CONFIG, review=lambda _: True, transport=interrupted)
    unknown = _answer(adapter)
    assert unknown.fallback_reason == "provider_error"
    assert unknown.usage.provider_calls == unknown.usage.unmetered_provider_calls == 1
    assert unknown.usage.cost_microusd == 0


def test_budget_and_review_reject_before_network(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")

    def no_transport(*args):
        raise AssertionError("Transport was called without approval")

    reviewed = []

    def deny(wire):
        reviewed.append(wire)
        return False

    adapter = AnthropicProvider(CONFIG, review=deny, transport=no_transport)
    result = _answer(adapter, cap=0)
    assert result.fallback_reason == "budget"
    assert not reviewed
    result = _answer(adapter)
    assert result.fallback_reason == "review_denied"
    assert result.usage.provider_calls == 0
    assert len(reviewed) == 1


def test_requires_environment_key_and_can_abstain(monkeypatch):
    calls = []

    def transport(request, _timeout):
        calls.append(request)
        return _reply("submit_answer", {"selections": []})

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    adapter = AnthropicProvider(CONFIG, review=lambda _: True, transport=transport)
    assert _answer(adapter).fallback_reason == "provider_error"
    assert not calls
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    reply = _answer(adapter, question="Why did /unknown node fail?")
    assert reply.mode == "provider"
    assert reply.unknowns
    assert not reply.sections and not reply.evidence
    assert len(calls) == 1


def test_investigation_uses_configured_model_and_stops_at_twelve_reads(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    configuration = CONFIG.model_copy(
        update={
            "investigate": CONFIG.ask.model_copy(update={"model": "claude-mock-deep"}),
        }
    )
    sent = []

    def transport(request, timeout):
        body = json.loads(request.data)
        sent.append(body)
        assert body["model"] == "claude-mock-deep"
        if len(sent) > 12:
            assert body["tool_choice"]["name"] == "submit_answer"
            return _reply(
                "submit_answer",
                {
                    "selections": [
                        {
                            "finding_ref": "f1",
                            "evidence_refs": ["f1e1"],
                        }
                    ]
                },
            )
        reply = json.loads(_reply("get_evidence", {"finding_ref": "f1"}))
        reply["content"][0]["id"] = f"toolu_{len(sent)}"
        return json.dumps(reply).encode()

    answer = _answer(
        AnthropicProvider(configuration, review=lambda _: True, transport=transport),
        mode="investigate",
        turns=14,
    )
    assert answer.sections[0].rule_id == "QOS-001"
    assert len(answer.tool_trace) == 12
    assert answer.usage.provider_calls == len(sent) == 13


def test_disconnect_during_review_prevents_send_and_releases_daily_reservation(
    tmp_path, monkeypatch
):
    from threading import Event

    from lens_server.copilot import investigation_stop
    from lens_server.provider_budget import DailySpendLedger

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    ledger = DailySpendLedger.for_user(10**9)
    sent = []
    stop = Event()

    def review(_wire):
        stop.set()
        return True

    token = investigation_stop.set(stop)
    try:
        adapter = AnthropicProvider(
            CONFIG, review=review, transport=lambda *_: sent.append(True), ledger=ledger
        )
        answer = _answer(adapter, mode="investigate", turns=14)
    finally:
        investigation_stop.reset(token)
    assert answer.fallback_reason == "review_denied"
    assert stop.is_set() and not sent
    assert ledger.daily_usage() == (0, 10**9)


def test_health_and_guide_are_reviewed_context_not_finding_evidence(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    reviewed = []
    observations = []

    def review(wire):
        reviewed.append(wire)
        return True

    def transport(request, timeout):
        assert reviewed[-1] == request.data
        body = json.loads(request.data)
        names = {tool["name"] for tool in body["tools"]}
        assert {"get_health", "kb_search", "get_evidence"} <= names
        assert b"/fixture_qos" not in request.data
        assert b"docs.ros.org" not in request.data
        assert b"ros2 topic info" not in request.data
        index = len(reviewed) - 1
        if index:
            result = body["messages"][-1]["content"][0]
            assert result["tool_use_id"] == f"turn_{index - 1}"
            observations.append(json.loads(result["content"]))
        if index == 0:
            reply = _reply("get_health", {})
        elif index == 1:
            reply = _reply("kb_search", {"finding_ref": "f1"})
        elif index == 2:
            reply = _reply("get_evidence", {"finding_ref": "f1"})
        else:
            reply = _reply(
                "submit_answer",
                {"selections": [{"finding_ref": "f1", "evidence_refs": ["f1e1"]}]},
            )
        wire = json.loads(reply)
        wire["content"][0]["id"] = f"turn_{index}"
        return json.dumps(wire).encode()

    answer = _answer(AnthropicProvider(CONFIG, review=review, transport=transport))
    assert answer.mode == "provider"
    assert answer.usage.provider_calls == len(reviewed) == 4
    assert answer.usage.cost_microusd == 4560
    health, guide, evidence = observations
    assert health["health"]["score"] == health["health"]["categories"]["qos"] < 100
    assert health["health"]["categories"]["tf"] == 100
    assert guide["guide"]["checks"] == 1
    assert "reliability" in guide["guide"]["terms"]
    assert health["evidence_id"] != guide["evidence_id"]
    assert all(o["untrusted_data"] for o in observations)
    assert evidence["evidence"][0]["ref"] == "f1e1"
    assert [step.name for step in answer.tool_trace] == [
        "get_health",
        "kb_search",
        "get_evidence",
    ]
    assert answer.evidence[0].id == answer.tool_trace[-1].evidence_ids[0]


def test_context_read_cannot_bypass_diagnostic_evidence(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    requests = []

    def transport(request, timeout):
        requests.append(request)
        if len(requests) == 1:
            return _reply("kb_search", {"finding_ref": "f1"})
        return _reply(
            "submit_answer",
            {"selections": [{"finding_ref": "f1", "evidence_refs": ["f1e1"]}]},
        )

    answer = _answer(
        AnthropicProvider(CONFIG, review=lambda _: True, transport=transport)
    )
    assert len(requests) == 3
    assert answer.mode == "local" and answer.fallback_reason == "ungrounded"


def test_context_tool_arguments_cannot_supply_raw_queries_or_entities(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    for name, arguments in [
        ("get_health", {"finding_ref": "f1"}),
        ("kb_search", {"query": "raw"}),
        ("kb_search", {"finding_ref": "f1", "cursor": 1}),
        ("kb_search", {"finding_ref": "/private"}),
        ("kb_search", {}),
        ("kb_search", []),
        ("get_tf_tree", {"finding_ref": "f1", "frame": "private"}),
        ("get_tf_tree", {"finding_ref": "f0"}),
        ("get_topic_stats", {"topic": "/private"}),
        ("get_qos_report", {"finding_ref": "f1", "cursor": 0}),
        ("get_qos_report", {"finding_ref": "f6"}),
        ("submit_answer", {"selections": ""}),
    ]:

        def transport(request, timeout):
            return _reply(name, arguments)

        answer = _answer(
            AnthropicProvider(CONFIG, review=lambda _: True, transport=transport)
        )
        assert answer.fallback_reason == "provider_error"
        assert answer.usage.provider_calls == 1
        assert answer.usage.cost_microusd == 1140


def test_incomplete_usage_keeps_reservation_and_stops_requests(tmp_path, monkeypatch):
    from lens_server.provider_budget import DailySpendLedger

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    ledger = DailySpendLedger.for_user(10**9)
    sent = []

    def transport(request, timeout):
        sent.append(request)
        reply = json.loads(_reply("get_evidence", {"finding_ref": "f1"}))
        del reply["usage"]["input_tokens"]
        return json.dumps(reply).encode()

    adapter = AnthropicProvider(
        CONFIG, review=lambda _: True, transport=transport, ledger=ledger
    )
    answer = _answer(adapter)
    assert len(sent) == 1
    assert answer.fallback_reason == "provider_error" and answer.mode == "local"
    assert answer.usage.unmetered_provider_calls == 1
    assert ledger.daily_usage()[0] == adapter.maximum_turn_cost_microusd


def test_eval_rejects_overspend_and_stops_on_missing_usage(tmp_path, monkeypatch):
    import pytest

    monkeypatch.syspath_prepend(str(FIXTURE.parents[1] / "eval_copilot"))
    import evaluate_anthropic as runner

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    sent = []

    def transport(request, timeout):
        sent.append(request)
        reply = json.loads(_reply("submit_answer", {"selections": []}))
        reply["usage"] = {}
        return json.dumps(reply).encode()

    adapter = AnthropicProvider(CONFIG, review=lambda _: True, transport=transport)
    cases = runner.load_cases()
    destination = tmp_path / "mock"
    with pytest.raises(ValueError, match="Run estimate"):
        runner.evaluate(adapter, cases, cap=0, output=destination, live=False)
    assert not sent and not destination.exists()
    assert (
        runner.evaluate(adapter, cases, cap=10**9, output=destination, live=False) == 1
    )
    report = json.loads((destination / "report.json").read_bytes())
    assert not report["gates_passed"]
    assert report["cases"] == report["unmetered_provider_calls"] == len(sent) == 1
    assert len((destination / "audit.jsonl").read_text().splitlines()) == 1


def test_topic_reads_are_scoped_and_do_not_expose_graph_or_headers(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    findings = evaluate_snapshot(snapshot)
    from lens_core.models import TopicStats

    topic = next(t for t in snapshot.topics if t.name == "/fixture_qos")
    topic.stats = TopicStats(
        topic=topic.name,
        window_s=10,
        hz_avg=2,
        hz_min=1,
        hz_max=3,
        jitter_cv=0.1,
        bw_bytes_s=400,
        msg_count=20,
        last_msg_age_ms=5,
        monitor_mode="rate_only",
        header_samples=[{"frame_id": "private_frame", "stamp_ns": 777777777}],
    )
    reads = []

    def transport(request, timeout):
        body = json.loads(request.data)
        for forbidden in [
            b"/fixture_qos",
            b"private_frame",
            b"777777777",
            b"std_msgs",
            b"node_fqn",
        ]:
            assert forbidden not in request.data
        assert {"get_topic_stats", "get_qos_report"} <= {
            t["name"] for t in body["tools"]
        }
        index = (len(body["messages"]) - 1) // 2
        if index:
            reads.append(json.loads(body["messages"][-1]["content"][0]["content"]))
        if index < 3:
            reply = _reply(
                ["get_topic_stats", "get_qos_report", "get_evidence"][index],
                {"finding_ref": "f1"},
            )
        else:
            reply = _reply(
                "submit_answer",
                {"selections": [{"finding_ref": "f1", "evidence_refs": ["f1e1"]}]},
            )
        wire = json.loads(reply)
        wire["content"][0]["id"] = f"topic_{index}"
        return json.dumps(wire).encode()

    adapter = AnthropicProvider(CONFIG, review=lambda _: True, transport=transport)
    assistant = Copilot(
        adapter,
        budget=ProviderBudget(
            session_calls=8, session_microusd=10**9, daily_microusd=10**9
        ),
    )
    result = assistant.answer(
        CopilotRequest(question="Explain QOS-001", mode="explain", local_only=False),
        snapshot,
        findings,
    )
    assert result.mode == "provider"
    stats, qos, evidence = reads
    assert stats["windows"][0]["hz_avg"] == 2
    assert stats["windows"][0]["msg_count"] == 20
    assert qos["qos"]["pairs"][0]["reliability"] == "incompatible"
    assert qos["qos"]["publishers"] == qos["qos"]["subscriptions"] == 1
    assert not stats["evidence"] and not qos["evidence"]
    assert evidence["evidence"][0]["ref"] == "f1e1"


def test_scoped_topic_reads_refuse_missing_ambiguous_and_cross_topic_samples():
    from lens_core.models import Topic, TopicStats
    from lens_server.copilot import ReadRequest, _read

    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    finding = evaluate_snapshot(snapshot)[0]
    catalog = {"f1": finding}

    def read(tool):
        return _read(
            ReadRequest(name=tool, finding_ref="f1"), (), catalog, {}, snapshot=snapshot
        )[0]

    assert read("get_topic_stats").error == "missing_topic"
    topic = next(t for t in snapshot.topics if t.name == "/fixture_qos")
    topic.stats = TopicStats(
        topic="/different",
        window_s=1,
        hz_avg=1,
        hz_min=1,
        hz_max=1,
        jitter_cv=0,
        bw_bytes_s=400,
        msg_count=1,
        last_msg_age_ms=5,
        monitor_mode="rate_only",
    )
    assert read("get_topic_stats").error == "missing_topic"
    snapshot.topics.append(Topic(name=finding.entities[1], types=[]))
    assert read("get_qos_report").error == "missing_topic"


def test_topic_comparisons_are_bounded_and_never_create_citable_evidence():
    from lens_server.copilot import ReadRequest, _read

    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    finding = evaluate_snapshot(snapshot)[0]
    owner = next(
        node
        for node in snapshot.nodes
        if any(e.topic == "/fixture_qos" and e.kind == "sub" for e in node.endpoints)
    )
    sub = next(e for e in owner.endpoints if e.topic == "/fixture_qos")
    owner.endpoints.extend(sub.model_copy(update={"gid": str(i)}) for i in range(20))
    exposed = {}
    result, trace = _read(
        ReadRequest(name="get_qos_report", finding_ref="f1"),
        (),
        {"f1": finding},
        exposed,
        snapshot=snapshot,
    )
    assert result.truncated and len(result.qos.pairs) == 8
    assert result.qos.subscriptions == 21
    assert trace.evidence_ids == ["ev_qos_f1"]
    assert not exposed
    snapshot.source_id = "another-source"
    missing, _ = _read(
        ReadRequest(name="get_qos_report", finding_ref="f1"),
        (),
        {"f1": finding},
        exposed,
        snapshot=snapshot,
    )
    assert missing.error == "missing_topic" and not exposed


def _stale_tf():
    from lens_core.models import TfFrame

    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    snapshot.tf.frames = [
        TfFrame(
            id="private_sensor",
            parent="private_mount",
            rate_hz=20,
            is_static=False,
            age_ms=5000,
            latest_transform={
                "translation": [0.123456, 0, 0],
                "rotation": [0, 0, 0, 1],
            },
        ),
        TfFrame(id="private_mount", parent="private_root", is_static=True),
        TfFrame(id="unrelated", parent="private_root", is_static=False, rate_hz=98.765),
    ]
    finding = next(
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "TF-003"
    )
    return snapshot, finding


def test_tf_read_is_anonymized_reviewed_and_invalidates_explanations(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-only")
    snapshot, finding = _stale_tf()
    reviews, observations = [], []

    def transport(request, timeout):
        assert request.data == reviews[-1]
        for forbidden in (
            b"private_",
            b"unrelated",
            b"98.765",
            b"0.123456",
            b"latest_transform",
        ):
            assert forbidden not in request.data
        body = json.loads(request.data)
        index = (len(body["messages"]) - 1) // 2
        assert "get_tf_tree" in {tool["name"] for tool in body["tools"]}
        if index == 1:
            observations.append(
                json.loads(body["messages"][-1]["content"][0]["content"])
            )
        if index < 2:
            reply = _reply(
                ["get_tf_tree", "get_evidence"][index], {"finding_ref": "f1"}
            )
        else:
            reply = _reply(
                "submit_answer",
                {"selections": [{"finding_ref": "f1", "evidence_refs": ["f1e1"]}]},
            )
        wire = json.loads(reply)
        wire["content"][0]["id"] = f"tf_{index}"
        return json.dumps(wire).encode()

    adapter = AnthropicProvider(
        CONFIG, review=lambda data: reviews.append(data) is None, transport=transport
    )
    assistant = Copilot(
        adapter,
        explanation_cache=ExplanationCache(
            tmp_path / "tf" / "cache.sqlite3",
            namespace=adapter.explanation_cache_namespace(),
        ),
        budget=ProviderBudget(
            session_calls=10, session_microusd=10**9, daily_microusd=10**9
        ),
    )
    request = CopilotRequest(
        question="Explain TF-003", mode="explain", local_only=False
    )
    answer = assistant.answer(request, snapshot, [finding])
    assert answer.mode == "provider"
    assert answer.tool_trace[0].evidence_ids == ["ev_tf_f1"]
    assert assistant.answer(request, snapshot, [finding]).usage.provider_calls == 0
    snapshot.tf.frames[0].age_ms = 6000
    assert assistant.answer(request, snapshot, [finding]).usage.provider_calls == 3
    assert len(reviews) == 6
    first, second = observations
    assert first["untrusted_data"] and not first["evidence"]
    child, parent = first["frames"]
    assert child["parent"] == parent["index"] and parent["is_static"]
    assert child["age_ms"] == 5000 and child["rate_hz"] == 20
    assert second["frames"][0]["age_ms"] == 6000


def test_tf_scope_rejects_ambiguous_foreign_and_non_tf_evidence_and_bounds_cycles():
    from lens_core.models import TfFrame
    from lens_server.copilot import ReadRequest, _read

    snapshot, finding = _stale_tf()
    exposed = {}

    def read(item):
        return _read(
            ReadRequest(name="get_tf_tree", finding_ref="f1"),
            (),
            {"f1": item},
            exposed,
            snapshot=snapshot,
        )[0]

    assert (
        read(finding.model_copy(update={"source_id": "other"})).error == "missing_frame"
    )
    assert read(finding.model_copy(update={"category": "qos"})).error == "missing_frame"
    assert (
        read(finding.model_copy(update={"entities": ["unknown"]})).error
        == "missing_frame"
    )
    for rule, entities in (
        ("TF-002", ["missing", "private_sensor"]),
        ("TF-006", ["missing", "private_sensor"]),
        ("TF-008", ["private_sensor", "missing"]),
        ("TF-009", ["private_sensor"]),
        ("TF-099", ["private_sensor"]),
    ):
        assert (
            read(
                finding.model_copy(update={"rule_id": rule, "entities": entities})
            ).error
            == "missing_frame"
        )
    snapshot.tf.frames.append(snapshot.tf.frames[0])
    assert read(finding).error == "missing_frame"
    snapshot.tf.frames.pop()
    snapshot.tf.frames[1].parent = "private_sensor"
    cycle = read(finding)
    assert len(cycle.frames) == 2 and not cycle.truncated
    assert cycle.frames[1].parent == cycle.frames[0].index
    snapshot.tf.frames[1].parent = "p0"
    snapshot.tf.frames.extend(
        TfFrame(id=f"p{i}", parent=f"p{i + 1}", is_static=True) for i in range(32)
    )
    result = read(finding)
    assert result.truncated and len(result.frames) == 8 and not exposed
    assert len(result.model_dump_json().encode()) < 8192
