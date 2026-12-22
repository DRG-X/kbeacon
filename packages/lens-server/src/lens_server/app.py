"""Local web, diagnostics, and agent connections."""

import asyncio
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from threading import Event
from typing import Literal
from urllib.parse import urlsplit

from fastapi import (
    APIRouter,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from lens_core.branding import PRODUCT_NAME
from lens_core.diagnostics import HealthReport, QosReport, health_report, qos_report
from lens_core.models import (
    Action,
    Contract,
    Finding,
    LogEntry,
    Node,
    NodeParameter,
    ObserverBudget,
    Service,
    Snapshot,
    TfSnapshot,
    Topic,
    TopicStats,
)
from lens_core.pipeline import PipelineCapture, PipelineReport, analyze_pipeline
from lens_core.qos_advice import QosRole
from lens_core.rules import UnknownSnapshotRule
from lens_core.transforms import TransformQuery, TransformResult, lookup_transform
from pydantic import AwareDatetime, BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from lens_server.bags import BagService, bag_routes
from lens_server.control import (
    CommandBroker,
    MonitorCommand,
    MonitorRequest,
    check_origin,
)
from lens_server.copilot import (
    AuditEntry,
    Copilot,
    CopilotAnswer,
    CopilotRequest,
    investigation_stop,
)
from lens_server.credentials import change_key
from lens_server.knowledge import qos_profiles
from lens_server.read_tools import (
    EvidencePage,
    KnowledgeHit,
    RuleHit,
    RuleRequest,
    SearchRequest,
    rule_results,
    search_knowledge,
)
from lens_server.reviewed_dashboard import DashboardMeter, ReviewedDashboard
from lens_server.store import SnapshotStore
from lens_server.workspace import WorkspaceService, workspace_routes

NO_SNAPSHOT = "No graph snapshot is available"
MAX_AGENT_MESSAGE = 8 * 1024 * 1024


class LocalPlan(BaseModel):
    plan: Literal["Free (local)"] = "Free (local)"
    keyring_enabled: bool
    waitlist: str | None


class HealthResponse(BaseModel):
    status: Literal["ok"]


class VersionResponse(BaseModel):
    version: str


class GraphUnavailableResponse(BaseModel):
    detail: str


class ExplainRequest(Contract):
    finding_id: str = Field(min_length=1)
    source: str | None = None


class AcknowledgeRequest(Contract):
    acknowledged: bool = Field(strict=True)


class AgentFrame(Contract):
    type: Literal["graph_snapshot"]
    schema_version: Literal[1]
    agent_id: str = Field(min_length=1, max_length=200)
    snapshot: Snapshot


def bearer_matches(authorization: str | None, token: str | None) -> bool:
    if not token or not authorization or not authorization.startswith("Bearer "):
        return False
    return secrets.compare_digest(authorization[7:].encode(), token.encode())


def fqn(path: str) -> str:
    return "/" + path.lstrip("/")


def create_app(
    snapshot: Snapshot | None = None,
    *,
    store: SnapshotStore | None = None,
    database: Path | None = None,
    agent_token: str | None = None,
    access_token: str | None = None,
    ui_directory: Path | None = None,
    allowed_hosts: list[str] | None = None,
    keyring_enabled: bool = False,
    product_origin: str | None = None,
    commands: CommandBroker | None = None,
    bags: BagService | None = None,
    copilot: Copilot | None = None,
    reviewed_dashboard: ReviewedDashboard | None = None,
    workspace: WorkspaceService | None = None,
) -> FastAPI:
    supplied_store = store is not None
    active_store = store or SnapshotStore(database)
    broker = commands or CommandBroker()
    assistant = (
        reviewed_dashboard.copilot if reviewed_dashboard else copilot or Copilot()
    )
    if snapshot is not None:
        active_store.record(snapshot)
    server_version = version("lens-server")
    api = APIRouter(prefix="/api/v1")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            if workspace is not None:
                await run_in_threadpool(workspace.start_monitor)
            yield
        finally:
            if workspace is not None:
                await run_in_threadpool(workspace.close_monitor)
            if bags is not None:
                await run_in_threadpool(bags.close)
            if not supplied_store:
                active_store.close()

    def graph(
        source: str | None = None, *, at: AwareDatetime | None = None
    ) -> Snapshot:
        current = active_store.latest(source, at=at)
        if current is None:
            raise HTTPException(status_code=503, detail=NO_SNAPSHOT)
        return current

    @api.get("/health", operation_id="getHealth", tags=["system"])
    def get_health() -> HealthResponse:
        return HealthResponse(status="ok")

    @api.get("/version", operation_id="getVersion", tags=["system"])
    def get_version() -> VersionResponse:
        return VersionResponse(version=server_version)

    @api.get(
        "/settings/observer-budget", operation_id="getObserverBudget", tags=["system"]
    )
    def get_observer_budget() -> ObserverBudget:
        return ObserverBudget()

    @api.get("/sources", operation_id="getSources", tags=["graph"])
    def get_sources() -> list[str]:
        return active_store.sources()

    @api.get(
        "/graph",
        operation_id="getGraph",
        tags=["graph"],
        responses={
            503: {"model": GraphUnavailableResponse, "description": NO_SNAPSHOT}
        },
    )
    def get_graph(
        source: str | None = None, at: AwareDatetime | None = None
    ) -> Snapshot:
        return graph(source, at=at)

    @api.post("/kb/search", operation_id="searchKnowledge", tags=["copilot"])
    def kb_search(body: SearchRequest) -> EvidencePage[KnowledgeHit]:
        return search_knowledge(body)

    @api.post("/rules/run", operation_id="runRule", tags=["doctor"])
    def run_rule(body: RuleRequest, source: str | None = None) -> EvidencePage[RuleHit]:
        snapshot = active_store.latest(source)
        if snapshot is None:
            result = rule_results(body.rule_id, [], None)
            result.error = "no_snapshot"
            return result
        scope = f"{snapshot.source_id}/{snapshot.ts.isoformat()}/{body.rule_id}"
        try:
            findings = active_store.diagnose(snapshot, rule_id=body.rule_id)
        except UnknownSnapshotRule:
            result = rule_results(scope, [], None)
            result.error = "unknown_rule"
            return result
        return rule_results(scope, findings, body.cursor)

    @api.get("/nodes", operation_id="getNodes", tags=["graph"])
    def get_nodes(source: str | None = None) -> list[Node]:
        return graph(source).nodes

    def node_details(name: str, source: str | None) -> Node:
        for node in graph(source).nodes:
            if node.fqn == fqn(name):
                return node
        raise HTTPException(status_code=404, detail="Node not observed")

    @api.get("/nodes/{name:path}", operation_id="getNode", tags=["graph"])
    def get_node(name: str, source: str | None = None) -> Node:
        return node_details(name, source)

    @api.get("/topics", operation_id="getTopics", tags=["graph"])
    def get_topics(source: str | None = None) -> list[Topic]:
        return graph(source).topics

    @api.get("/topics/{name:path}/stats", operation_id="getTopicStats", tags=["graph"])
    def get_topic_stats(name: str, source: str | None = None) -> list[TopicStats]:
        for topic in graph(source).topics:
            if topic.name == fqn(name):
                return topic.windows or (
                    [topic.stats] if topic.stats is not None else []
                )
        raise HTTPException(status_code=404, detail="Topic not observed")

    @api.post(
        "/topics/{name:path}/monitor",
        operation_id="setTopicMonitor",
        tags=["graph"],
        status_code=202,
    )
    def set_topic_monitor(
        name: str, settings: MonitorRequest, request: Request, source: str | None = None
    ) -> MonitorCommand:
        check_origin(request, authenticated=access_token is not None)
        snapshot = graph(source)
        topic = fqn(name)
        if not any(item.name == topic for item in snapshot.topics):
            raise HTTPException(status_code=404, detail="Topic not observed")
        command = MonitorCommand(
            topic=topic, mode=settings.mode, fields=settings.fields
        )
        if not broker.put(snapshot.source_id, command):
            raise HTTPException(status_code=429, detail="The monitoring queue is full")
        return command

    @api.get("/services", operation_id="getServices", tags=["graph"])
    def get_services(source: str | None = None) -> list[Service]:
        return graph(source).services

    @api.get("/actions", operation_id="getActions", tags=["graph"])
    def get_actions(source: str | None = None) -> list[Action]:
        return graph(source).actions

    @api.get("/tf", operation_id="getTf", tags=["graph"])
    def get_tf(source: str | None = None) -> TfSnapshot:
        return graph(source).tf

    @api.post("/tf/lookup", operation_id="lookupTf", tags=["graph"])
    def lookup_tf(
        request: TransformQuery, source: str | None = None
    ) -> TransformResult:
        return lookup_transform(graph(source, at=request.at).tf, request)

    @api.get("/qos/{topic:path}", operation_id="getQos", tags=["graph"])
    def get_qos(
        topic: str, source: str | None = None, role: QosRole | None = None
    ) -> QosReport:
        report = qos_report(
            graph(source), fqn(topic), profiles=qos_profiles(), role=role
        )
        if report is None:
            raise HTTPException(status_code=404, detail="Topic not observed")
        return report

    @api.get("/findings", operation_id="getFindings", tags=["doctor"])
    def get_findings(
        source: str | None = None, include_resolved: bool = False
    ) -> list[Finding]:
        selected = graph(source).source_id
        return active_store.findings(selected, include_resolved=include_resolved)

    @api.get("/findings/{finding_id}", operation_id="getFinding", tags=["doctor"])
    def get_finding(finding_id: str, source: str | None = None) -> Finding:
        live = graph(source)
        for finding in [
            *active_store.findings(live.source_id),
            *active_store.diagnose(live),
        ]:
            if finding.id == finding_id:
                return finding
        raise HTTPException(status_code=404, detail="Finding not observed")

    @api.post(
        "/findings/{finding_id}/acknowledgement",
        operation_id="acknowledgeFinding",
        tags=["doctor"],
    )
    def acknowledge_finding(
        finding_id: str,
        acknowledgement: AcknowledgeRequest,
        request: Request,
        source: str | None = None,
    ) -> Finding:
        check_origin(request, authenticated=access_token is not None)
        active = active_store.acknowledge(
            graph(source).source_id,
            finding_id,
            acknowledged=acknowledgement.acknowledged,
        )
        if active is None:
            raise HTTPException(status_code=404, detail="Active finding not observed")
        return active

    @api.post("/doctor/run", operation_id="runDoctor", tags=["doctor"])
    def run_doctor(source: str | None = None) -> HealthReport:
        live = graph(source)
        return health_report(live, active_store.diagnose(live))

    @api.get("/logs", operation_id="getLogs", tags=["graph"])
    def get_logs(
        source: str | None = None,
        node: str | None = None,
        level: str | None = None,
    ) -> list[LogEntry]:
        return active_store.logs(graph(source).source_id, node=node, level=level)

    @api.get("/params/{node:path}", operation_id="getParams", tags=["graph"])
    def get_params(node: str, source: str | None = None) -> list[NodeParameter]:
        return node_details(node, source).parameters

    @api.post("/ai/explain", operation_id="explainFinding", tags=["doctor"])
    def explain_finding(request: ExplainRequest) -> Finding:
        """Return the deterministic explanation, evidence, and suggested fix hints."""
        return get_finding(request.finding_id, request.source)

    def require_local_dashboard(request: Request, *, require_origin: bool) -> None:
        loopback = {"127.0.0.1", "::1"}
        if (
            request.url.hostname not in loopback | {"localhost"}
            or request.client is None
            or request.client.host not in loopback
        ):
            raise HTTPException(403, "Use the loopback dashboard")
        if require_origin or "origin" in request.headers:
            check_origin(request, authenticated=False)

    @api.get("/settings/plan", operation_id="getLocalPlan")
    def local_plan() -> LocalPlan:
        link = None
        if product_origin:
            base = urlsplit(product_origin)
            if (
                base.scheme == "https"
                and base.hostname
                and base.netloc == base.hostname
            ):
                link = f"https://{base.hostname}/pricing/"
        return LocalPlan(keyring_enabled=keyring_enabled, waitlist=link)

    @api.post("/settings/credential/{provider}", operation_id="changeCredential")
    async def credential(
        provider: Literal["anthropic", "openai"], request: Request
    ) -> Response:
        if not keyring_enabled or access_token:
            raise HTTPException(403, "OS keyring setup disabled")
        require_local_dashboard(request, require_origin=True)
        # Read bounded raw bytes after origin checks. Framework validation
        # errors on a structured field could otherwise echo a submitted secret.
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Expected credential bytes")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(413, "Credential too long")
            raw.extend(chunk)
        if any(b < 33 or b > 126 for b in raw):
            raise HTTPException(400, "Invalid credential characters")
        if not raw and request.headers.get("x-roslens-remove") != "yes":
            raise HTTPException(400, "Empty credential")
        if not await run_in_threadpool(
            change_key, provider, raw.decode("ascii") or None
        ):
            raise HTTPException(503, "Cannot update the OS keyring")
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    def copilot_reply(body: CopilotRequest, request: Request) -> CopilotAnswer:
        notes = None
        if reviewed_dashboard is not None and not body.local_only:
            require_local_dashboard(request, require_origin=True)
        elif copilot is not None and not body.local_only:
            check_origin(
                request,
                authenticated=bearer_matches(
                    request.headers.get("authorization"), access_token
                ),
            )
        if body.workspace_notes:
            check_origin(request, authenticated=False)
            loopback = {"127.0.0.1", "::1"}
            if (
                not body.local_only
                or request.url.hostname not in loopback | {"localhost"}
                or request.client is None
                or request.client.host not in loopback
            ):
                raise HTTPException(
                    403,
                    "Use the loopback dashboard in local-only mode for workspace notes",
                )
            if workspace is not None:
                notes = workspace.local_notes()
        live = graph(body.source)
        findings = active_store.diagnose(live)
        if reviewed_dashboard is not None and not body.local_only:
            try:
                reply = reviewed_dashboard.answer(body, live, findings)
            except (OSError, sqlite3.Error, ValueError):
                reply = assistant.answer(
                    body.model_copy(update={"local_only": True}), live, findings
                )
                reply.fallback_reason = "provider_error"
        else:
            reply = assistant.answer(body, live, findings)
        if body.workspace_notes:
            if notes is None:
                reply.unknowns.append(
                    "Workspace notes are unavailable. Configure a workspace and add .lens/notes.md."
                )
            else:
                reply.workspace_notes = notes
        return reply

    @api.post("/ai/answer", operation_id="askCopilot", tags=["copilot"])
    async def ask_copilot(
        body: CopilotRequest, request: Request, response: Response
    ) -> CopilotAnswer:
        if body.workspace_notes or not body.local_only:
            response.headers["Cache-Control"] = "no-store"
        if body.mode != "investigate" or body.local_only:
            return await run_in_threadpool(copilot_reply, body, request)

        stop = Event()

        async def observe_disconnect() -> None:
            # FastAPI has consumed the request body. Only this task reads the
            # remaining ASGI events while the worker handles terminal review.
            while (await request.receive())["type"] != "http.disconnect":
                pass
            stop.set()

        token = investigation_stop.set(stop)
        monitor = asyncio.create_task(observe_disconnect())
        try:
            return await run_in_threadpool(copilot_reply, body, request)
        finally:
            stop.set()
            investigation_stop.reset(token)
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)

    @api.post("/ai/chat", operation_id="streamCopilot", tags=["copilot"])
    def chat_copilot(body: CopilotRequest, request: Request) -> StreamingResponse:
        answer = copilot_reply(body, request)
        events = (
            "event: answer\ndata: " + answer.model_dump_json() + "\n\n",
            "event: done\ndata: {}\n\n",
        )
        return StreamingResponse(
            iter(events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )

    @api.get("/ai/meter", operation_id="getCopilotMeter", tags=["copilot"])
    def copilot_meter(request: Request, response: Response) -> DashboardMeter | None:
        response.headers["Cache-Control"] = "no-store"
        if reviewed_dashboard is None:
            return None
        require_local_dashboard(request, require_origin=False)
        try:
            return reviewed_dashboard.meter()
        except (OSError, sqlite3.Error, ValueError):
            raise HTTPException(
                503, "The local provider budget is unavailable"
            ) from None

    @api.get("/ai/audit", operation_id="getCopilotAudit", tags=["copilot"])
    def audit_copilot(request: Request, response: Response) -> tuple[AuditEntry, ...]:
        response.headers["Cache-Control"] = "no-store"
        if reviewed_dashboard is not None:
            require_local_dashboard(request, require_origin=False)
        return assistant.audit()

    @api.post("/pipelines/analyze", operation_id="analyzePipeline", tags=["pipelines"])
    def pipeline(capture: PipelineCapture) -> PipelineReport:
        return analyze_pipeline(capture.spec, capture.events)

    application = FastAPI(
        title=f"{PRODUCT_NAME} API",
        version=server_version,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    if allowed_hosts is not None:
        application.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @application.middleware("http")
    async def require_access(request: Request, call_next):
        if access_token and not bearer_matches(
            request.headers.get("authorization"), access_token
        ):
            return JSONResponse(
                {"detail": "Bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        response = await call_next(request)
        if (
            keyring_enabled
            or reviewed_dashboard is not None
            or (workspace is not None and workspace.enable_writes)
        ):
            response.headers["X-Frame-Options"] = "DENY"
        return response

    @application.websocket("/ws/agent")
    async def agent_stream(websocket: WebSocket) -> None:
        if websocket.headers.get("origin") is not None or not bearer_matches(
            websocket.headers.get("authorization"), agent_token
        ):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        agent_id = None
        try:
            while True:
                event = await websocket.receive()
                if event["type"] == "websocket.disconnect":
                    return
                message = event.get("text")
                if not isinstance(message, str):
                    await websocket.close(code=1003)
                    return
                if len(message.encode()) > MAX_AGENT_MESSAGE:
                    await websocket.close(code=1009)
                    return
                try:
                    frame = AgentFrame.model_validate_json(message)
                except ValidationError:
                    await websocket.close(code=1007)
                    return
                if frame.agent_id != frame.snapshot.source_id or agent_id not in (
                    None,
                    frame.agent_id,
                ):
                    await websocket.close(code=1008)
                    return
                agent_id = frame.agent_id
                await run_in_threadpool(active_store.record, frame.snapshot)
                pending = broker.take(frame.agent_id)
                acknowledgement = {"type": "snapshot.accepted"}
                if pending:
                    await websocket.send_json(
                        {
                            **acknowledgement,
                            "commands": [
                                item.model_dump(mode="json") for item in pending
                            ],
                        }
                    )
                else:
                    await websocket.send_json(acknowledgement)
        except WebSocketDisconnect:
            return

    @application.websocket("/ws/live")
    async def live_stream(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            await websocket.close(code=1008)
            return
        if access_token and not bearer_matches(
            websocket.headers.get("authorization"), access_token
        ):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        source = websocket.query_params.get("source")
        previous = None
        try:
            while True:
                latest = await run_in_threadpool(active_store.latest, source)
                if latest is not None and (latest.source_id, latest.ts) != previous:
                    previous = (latest.source_id, latest.ts)
                    await websocket.send_json(
                        {
                            "type": "graph.delta",
                            "snapshot": latest.model_dump(mode="json"),
                        }
                    )
                try:
                    await asyncio.wait_for(websocket.receive_text(), timeout=1)
                except asyncio.TimeoutError:
                    continue
        except (WebSocketDisconnect, OSError):
            return

    bag_routes(api, bags, authenticated=access_token is not None)
    workspace_routes(api, workspace, graph, authenticated=access_token is not None)
    application.include_router(api)
    if ui_directory is not None and (ui_directory / "index.html").is_file():
        application.mount(
            "/", StaticFiles(directory=ui_directory, html=True), name="dashboard"
        )
    return application


app = create_app()
