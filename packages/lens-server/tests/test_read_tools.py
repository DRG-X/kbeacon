"""Exercise the same local evidence through search, rule evaluation and HTTP."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from lens_core.models import Snapshot
from lens_core.rules import Rule, evaluate_snapshot
from lens_server.app import create_app
from lens_server.knowledge import catalogue, search_entries
from lens_server.read_tools import SearchRequest, rule_results, search_knowledge

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
)


def test_local_search_cites_sources_and_scopes_by_rule_and_distribution():
    entries = catalogue()
    assert len(entries) >= 131 and len({e.id for e in entries}) == len(entries)
    assert all(
        e.links and all(url.startswith("https://") for url in e.links) for e in entries
    )
    results = search_entries("qos-001 reliability", "jazzy")
    assert results[0].id == "qos-reliability-incompatible"
    assert all("QOS-001" in entry.related_rules for entry in results)
    assert not search_entries("QOS-999 reliability", "jazzy")
    assert (
        search_entries("action-fill-goal-failed", "jazzy")[0].id
        == "action-fill-goal-failed"
    )
    assert "action-fill-goal-failed" not in {
        entry.id for entry in search_entries("action-fill-goal-failed", "humble")
    }


def test_cursor_is_scoped_and_pages_are_bounded_and_complete():
    cursor = None
    seen = []
    evidence = set()
    while True:
        result = search_knowledge(SearchRequest(query="topic", cursor=cursor))
        assert result.error is None and result.items
        assert len(json.dumps(result.model_dump(), indent=2)) <= 8192
        assert result.evidence_id not in evidence
        evidence.add(result.evidence_id)
        seen.extend(item.id for item in result.items)
        if not result.truncated:
            assert result.next_cursor is None
            break
        cursor = result.next_cursor
        assert cursor
        stale = search_knowledge(
            SearchRequest(query="topic", distro="jazzy", cursor=cursor)
        )
        assert stale.error == "invalid_cursor" and not stale.items
    assert len(evidence) > 1
    assert seen == [item.id for item in search_entries("topic", None)]


def test_rule_run_is_scoped_and_does_not_modify_finding_state():
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    with TestClient(create_app(snapshot)) as client:
        state = client.get("/api/v1/findings").json()

        def run(rule, source=snapshot.source_id):
            return (
                client.post(
                    "/api/v1/rules/run",
                    params={"source": source},
                    json={"rule_id": rule},
                )
                .raise_for_status()
                .json()
            )

        result = run("QOS-001")
        [item] = result["items"]
        assert item["rule_id"] == "QOS-001" and item["evidence_ids"]
        assert result["error"] is None and result["evidence_id"].startswith("ev_")
        assert run("TF-010")["items"] == []
        assert run("QOS-999")["error"] == "unknown_rule"
        assert run("QOS-001", "absent")["error"] == "no_snapshot"
        assert client.get("/api/v1/findings").json() == state
        for invalid in (
            {"query": "  "},
            {"query": "x" * 257},
            {"query": "topic", "path": "file"},
        ):
            assert client.post("/api/v1/kb/search", json=invalid).status_code == 422


def test_single_rule_skips_other_evaluators_and_bounds_oversized_findings():
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())

    def unexpected(*_):
        raise AssertionError("Unselected evaluator ran")

    other = Rule("CUSTOM-OTHER", "qos", "info", ("LIVE",), unexpected)
    [finding] = evaluate_snapshot(snapshot, rule_id="QOS-001", extra_rules=(other,))
    large = finding.model_copy(update={"summary": "☃" * 10000})
    first = rule_results("scope", [finding, large], None)
    assert len(first.items) == 1 and first.truncated and first.next_cursor
    last = rule_results("scope", [finding, large], first.next_cursor)
    assert last.error == "item_too_large" and not last.items
    assert (
        rule_results("other", [finding, large], first.next_cursor).error
        == "invalid_cursor"
    )
