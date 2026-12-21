from pathlib import Path

from fastapi.testclient import TestClient
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.app import create_app
from lens_server.copilot import (
    Copilot,
    CopilotRequest,
    ProviderDraft,
    ProviderInput,
    ProviderTurn,
    ReadRequest,
    Selection,
)
from lens_server.workspace import WorkspaceService


class MockProvider:
    maximum_turn_cost_microusd = 0

    def __init__(self, *, invalid: bool = False) -> None:
        self.inputs: list[ProviderInput] = []
        self.invalid = invalid

    def complete(self, payload: ProviderInput) -> ProviderTurn:
        self.inputs.append(payload)
        if not payload.observations:
            detail = ReadRequest(name="get_evidence", finding_ref="f1")
        else:
            detail = ProviderDraft(
                selections=(
                    Selection(
                        finding_ref="f1",
                        evidence_refs=("f1e9" if self.invalid else "f1e1",),
                    ),
                )
            )
        return ProviderTurn(
            response=detail, input_tokens=10, output_tokens=5, cost_microusd=0
        )


FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
)


def test_workspace_notes_require_explicit_same_origin_local_mode(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    notes = workspace / ".lens/notes.md"
    notes.parent.mkdir(parents=True)
    text = "Fixture robot uses an isolated DDS domain.\n<script>fixture()</script>"
    notes.write_text(text)
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    provider = MockProvider()
    root = "http://127.0.0.1"
    address = ("127.0.0.1", 1234)
    app = create_app(
        snapshot=snapshot,
        workspace=WorkspaceService(workspace),
        copilot=Copilot(provider),
    )
    request = {"question": "Explain /fixture_qos"}
    selected = request | {"workspace_notes": True}
    route = "/api/v1/ai/answer"
    with TestClient(app, base_url=root, client=address) as client:
        assert client.post(route, json=request).json()["workspace_notes"] is None
        assert client.post(route, json=selected).status_code == 403
        headers = {"Origin": root}
        invalid = client.post(
            route, json=selected | {"local_only": False}, headers=headers
        )
        assert invalid.status_code == 403
        response = client.post(route, json=selected, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["workspace_notes"] == text
        assert response.json()["sections"][0]["rule_id"] == "QOS-001"
        notes.write_text("x" * 8193)
        assert client.post(route, json=selected, headers=headers).status_code == 422
        notes.unlink()
        notes.symlink_to(FIXTURE)
        assert client.post(route, json=selected, headers=headers).status_code == 422
    remote = create_app(snapshot=snapshot, workspace=WorkspaceService(workspace))
    with TestClient(remote, base_url=root, client=("203.0.113.15", 1234)) as client:
        assert (
            client.post(route, json=selected, headers={"Origin": root}).status_code
            == 403
        )
    assert not provider.inputs


def test_local_question_scopes_entities_with_sentence_periods() -> None:
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    [finding] = evaluate_snapshot(snapshot)
    service = Copilot()
    request = CopilotRequest(question="Explain the reliability of /fixture_qos.")
    assert service.answer(request, snapshot, [finding]).sections[0].rule_id == "QOS-001"

    path = "/workspace/src/driver.settings.yaml"
    anchored = finding.model_copy(update={"entities": [path]})
    ask = CopilotRequest(question=f"Explain the finding at {path}.")
    assert service.answer(ask, snapshot, [anchored]).sections[0].entities == [path]


def test_provider_http_calls_require_same_origin_or_an_authenticated_client() -> None:
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    provider = MockProvider()
    root = "http://127.0.0.1"
    payload = {"question": "Explain /fixture_qos", "local_only": False}
    routes = ("/api/v1/ai/answer", "/api/v1/ai/chat")
    other_origin = {"Origin": "https://other.example"}
    app = create_app(snapshot=snapshot, copilot=Copilot(provider))
    with TestClient(app, base_url=root) as client:
        for route in routes:
            assert (
                client.post(route, json=payload, headers=other_origin).status_code
                == 403
            )
            assert client.post(route, json=payload).status_code == 403
            preflight = client.options(
                route, headers=other_origin | {"Access-Control-Request-Method": "POST"}
            )
            assert "access-control-allow-origin" not in preflight.headers
        assert not provider.inputs
        for route in routes:
            response = client.post(route, json=payload, headers={"Origin": root})
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
        assert len(provider.inputs) == 4
        assert client.get("/api/v1/ai/audit").headers["cache-control"] == "no-store"

    authenticated = create_app(
        snapshot=snapshot, copilot=Copilot(provider), access_token="fixture-only"
    )
    blank_token = create_app(
        snapshot=snapshot, copilot=Copilot(provider), access_token=""
    )
    with TestClient(blank_token, base_url=root) as client:
        assert client.post(routes[0], json=payload).status_code == 403
    with TestClient(authenticated, base_url=root) as client:
        route = routes[0]
        assert client.post(route, json=payload).status_code == 401
        bearer = {"Authorization": "Bearer fixture-only"}
        assert (
            client.post(route, json=payload, headers=bearer | other_origin).status_code
            == 403
        )
        assert len(provider.inputs) == 4
        assert (
            client.post(route, json=payload, headers=bearer).json()["mode"]
            == "provider"
        )
        assert len(provider.inputs) == 6


def test_provider_can_only_select_returned_evidence_with_redacted_scope() -> None:
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    findings = evaluate_snapshot(snapshot)
    provider = MockProvider()
    service = Copilot(provider)
    request = CopilotRequest(
        question="Explain QOS-001 on /fixture_qos", local_only=False
    )
    answer = service.answer(request, snapshot, findings)
    assert answer.mode == "provider"
    assert answer.sections[0].rule_id == "QOS-001"
    assert answer.evidence[0].id in {entry.id for entry in findings[0].evidence}
    assert len(provider.inputs) == 2
    assert len(service.audit()) == 2
    assert "/fixture_qos" not in "".join(
        item.model_dump_json() for item in provider.inputs
    )


def test_invalid_provider_selection_returns_verifiable_local_evidence() -> None:
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    findings = evaluate_snapshot(snapshot)
    provider = MockProvider(invalid=True)
    service = Copilot(provider)
    request = CopilotRequest(question="Explain QOS-001", local_only=False)
    answer = service.answer(request, snapshot, findings)
    assert answer.mode == "local"
    assert answer.fallback_reason == "ungrounded"
    assert len(provider.inputs) == 3
    assert answer.evidence and answer.sections[0].rule_id == "QOS-001"
    local = service.answer(
        request.model_copy(update={"local_only": True}), snapshot, findings
    )
    assert local.usage.provider_calls == 0
    assert len(provider.inputs) == 3


def test_local_investigation_reads_each_ranked_candidate_before_paging():
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    [finding] = evaluate_snapshot(snapshot)
    candidates = [
        finding.model_copy(
            update={
                "id": f"finding-{i}",
                "evidence": [
                    finding.evidence[0].model_copy(update={"id": f"{i}-{j}"})
                    for j in range(10)
                ],
            }
        )
        for i in range(4)
    ]
    request = CopilotRequest(question="Why QOS-001?", mode="investigate")
    provider = MockProvider()
    reply = Copilot(provider).answer(request, snapshot, candidates)
    assert [section.finding_id for section in reply.sections] == [
        f"finding-{i}" for i in range(3)
    ]
    assert len(reply.tool_trace) == 12
    assert [step.evidence_ids for step in reply.tool_trace[:3]] == [
        [f"{i}-0", f"{i}-1"] for i in range(3)
    ]
    assert {chip.id for chip in reply.evidence} == {
        f"{i}-{j}" for i in range(3) for j in range(8)
    }
    assert not provider.inputs
    missing = request.model_copy(update={"source": "other"})
    unknown = Copilot().answer(missing, snapshot, candidates)
    assert unknown.unknowns and not unknown.tool_trace and not unknown.sections


def test_dashboard_disconnect_stops_investigation_before_next_provider_turn():
    import asyncio
    import json
    from threading import Event

    from lens_server.copilot import investigation_stop

    reviewing = Event()
    stopped = Event()

    class WaitingProvider(MockProvider):
        def complete(self, payload):
            event = investigation_stop.get()
            reviewing.set()
            if event is not None and event.wait(3):
                stopped.set()
            return super().complete(payload)

    provider = WaitingProvider()
    snapshot = Snapshot.model_validate_json(FIXTURE.read_bytes())
    app = create_app(snapshot=snapshot, copilot=Copilot(provider))
    body = json.dumps(
        {"mode": "investigate", "question": "Why QOS-001?", "local_only": False}
    ).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": "POST",
        "http_version": "1.1",
        "path": "/api/v1/ai/answer",
        "scheme": "http",
        "query_string": b"",
        "client": ("127.0.0.1", 3210),
        "server": ("127.0.0.1", 80),
        "headers": [
            (b"host", b"127.0.0.1"),
            (b"origin", b"http://127.0.0.1"),
            (b"content-type", b"application/json"),
        ],
    }

    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body}
        assert await asyncio.to_thread(reviewing.wait, 3)
        return {"type": "http.disconnect"}

    async def send(_message):
        pass

    asyncio.run(app(scope, receive, send))
    assert stopped.is_set()
    assert len(provider.inputs) == 1
    assert investigation_stop.get() is None
