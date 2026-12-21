"""Source analysis and reviewed authoring for a configured workspace."""

from collections.abc import Callable
from hashlib import sha256
from hmac import digest as authenticate
from ipaddress import ip_address
from logging import getLogger
from pathlib import Path
from secrets import compare_digest, token_bytes, token_hex
from threading import Lock, RLock
from time import monotonic
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from lens_core.models import CodeEntity, Contract, Finding, Snapshot
from pydantic import Field

from lens_server.control import check_origin

if TYPE_CHECKING:
    from lens_workspace import CodeGraph, WorkspaceScan
    from lens_workspace.authoring import PatchPreview
    from lens_workspace.codegraph import CodeFileAnalysis
    from lens_workspace.monitor import WorkspaceMonitor
    from lens_workspace.scaffold_provider import ScaffoldProvider
    from lens_workspace.scaffold_verify import ScaffoldDistro

logger = getLogger(__name__)
_REVIEW_LIMIT = 16
_REVIEW_TTL_S = 600


class WorkspacePackageInfo(Contract):
    name: str
    path: str
    version: str
    dependencies: list[str]
    build_types: list[str]


class WorkspaceOverview(Contract):
    label: str
    packages: list[WorkspacePackageInfo]
    files: int
    issues: list[str]
    revision: int = 0
    source_preview: bool = False
    generation_distro: Literal["humble", "jazzy", "lyrical"] | None = None
    generation_provider: bool = False


class WorkspaceCodeGraph(Contract):
    entities: list[CodeEntity]
    issues: list[str]


class LaunchParameterInfo(Contract):
    name: str
    type: Literal["bool", "integer", "double", "string", "array", "unknown"]
    value: bool | int | float | None


class LaunchNodeInfo(Contract):
    path: str
    line: int
    col: int
    package: str | None
    executable: str | None
    name: str | None
    namespace: str | None
    fqn: str | None
    conditional: bool
    remappings: list[tuple[str, str]]
    parameters: list[LaunchParameterInfo]
    unresolved: list[str]


class WorkspaceLaunchGraph(Contract):
    nodes: list[LaunchNodeInfo]
    issues: list[str]
    total_nodes: int
    total_issues: int


class SourceDiagnostic(Contract):
    code: str
    detail: str
    path: str
    line: int
    col: int
    severity: Literal["info", "warning", "error"]
    fixable: bool = False


class WorkspaceDiagnosis(Contract):
    diagnostics: list[SourceDiagnostic]
    issues: list[str]
    total_diagnostics: int
    total_issues: int


class SourceAnchor(Contract):
    file: str = Field(min_length=1, max_length=4096)
    line: int = Field(ge=1)
    col: int = Field(ge=1)


class SourcePreviewRequest(SourceAnchor):
    revision: int = Field(ge=1)


class DependencyFixRequest(SourceAnchor):
    code: Literal["DEP-004", "DEP-006"]


class WorkspaceFixPreview(Contract):
    digest: str
    files: list[str]
    diff: str


class DependencyFixPreview(WorkspaceFixPreview):
    pass


class QosFixRequest(Contract):
    topic: str = Field(min_length=2, max_length=256)
    subscriber: str = Field(min_length=2, max_length=256)


class WorkspaceSource(Contract):
    first_line: int
    lines: list[str]


class WorkspaceNodeMatch(Contract):
    code: SourceAnchor
    runtime_fqn: str
    method: Literal["name", "launch", "topic_overlap"]
    score: float


class WorkspaceMismatch(SourceAnchor):
    runtime_fqn: str
    topic: str | None
    field: str
    expected: str | int | float
    observed: tuple[str | int | float, ...]


class WorkspaceComparison(Contract):
    source: str
    matched_nodes: list[str]
    code_only: list[str]
    runtime_only: list[str]
    mismatches: list[str]
    ambiguous: list[str]
    matches: list[WorkspaceNodeMatch] = Field(default_factory=list)
    mismatch_details: list[WorkspaceMismatch] = Field(default_factory=list)
    rate_findings: list[Finding] = Field(default_factory=list)


class TemplateRequest(Contract):
    template: Literal[
        "node_py",
        "node_cpp",
        "lifecycle_py",
        "lifecycle_cpp",
        "composable_cpp",
        "service_server",
        "service_client",
        "action_server",
        "action_client",
        "interfaces_pkg",
        "launch_py",
        "params_yaml",
        "launch_test",
        "dockerfile",
        "devcontainer",
        "github_ci",
    ]
    name: str = Field(min_length=1, max_length=64)
    namespace: str = Field(default="", max_length=120)
    language: Literal["python", "cpp"] | None = None
    distro: Literal["humble", "jazzy", "lyrical"] | None = None


class TemplatePrompt(Contract):
    prompt: str = Field(min_length=1, max_length=512)
    use_provider: bool = Field(default=False, strict=True)


class TemplateConventions(Contract):
    language: str | None
    build_type: str | None
    python_naming: str | None
    cpp_naming: str | None
    parameter_naming: str | None = None
    publisher_depth: int | None = None
    test_layout: str | None
    formatters: list[str]
    license_identifier: str | None


class TemplatePreview(Contract):
    digest: str
    files: list[str]
    diff: str
    conventions: TemplateConventions | None = None
    apply_token: str | None = None


class ScaffoldApproval(Contract):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    apply_token: str = Field(pattern=r"^[0-9a-f]{32}$")


class ScaffoldUndo(Contract):
    undo_token: str = Field(pattern=r"^[0-9a-f]{32}$")
    proof: str = Field(pattern=r"^[0-9a-f]{64}$")


class TemplateVerification(Contract):
    image: str
    distro: Literal["humble", "jazzy", "lyrical"]
    package: str
    stages: tuple[str, ...]
    passed: bool
    log: str
    doctor_findings: tuple[Finding, ...]


class VerifiedTemplatePreview(TemplatePreview):
    verification: TemplateVerification


class MigrationRequest(Contract):
    from_distro: Literal["humble", "jazzy"]
    to_distro: Literal["jazzy", "lyrical"]


class MigrationFinding(Contract):
    title: str
    disposition: str
    path: str
    line: int
    recommendation: str
    source_url: str


class MigrationPreview(Contract):
    from_distro: str
    to_distro: str
    findings: list[MigrationFinding]
    diffs: list[str]
    issues: list[str]


class WorkspaceService:
    def __init__(
        self,
        root: Path,
        *,
        generation_distro: "ScaffoldDistro | None" = None,
        enable_writes: bool = False,
        generation_provider: "ScaffoldProvider | None" = None,
    ) -> None:
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Workspace root must be a directory")
        self._lock = RLock()
        self._generation_lock = Lock()
        self._diagnosis_lock = Lock()
        self._generation_distro = generation_distro
        self.generation_provider = generation_provider
        self.enable_writes = enable_writes
        self._undo_key = token_bytes(32)
        self._scaffold_reviews: dict[str, tuple[str, float, PatchPreview]] = {}
        self._cache: tuple[WorkspaceScan, CodeGraph] | None = None
        self._source_cache: dict[str, CodeFileAnalysis] = {}
        self._monitor: WorkspaceMonitor | None = None
        self._monitor_revision = 0
        self._revision = 0

    def start_monitor(self) -> None:
        try:
            from lens_workspace.monitor import WorkspaceMonitor
        except ImportError:
            return
        monitor = WorkspaceMonitor(self.root)
        try:
            monitor.start()
        except OSError:
            monitor.close()
            logger.warning(
                "Workspace file watching unavailable. Manual rescans remain available."
            )
            return
        with self._lock:
            self._monitor = monitor

    def close_monitor(self) -> None:
        with self._lock:
            monitor, self._monitor = self._monitor, None
        if monitor is not None:
            monitor.close()

    def local_notes(self) -> str | None:
        try:
            from lens_workspace._paths import read_workspace_file
        except ImportError as exc:
            raise HTTPException(
                503, "Install the private workspace analysis package"
            ) from exc
        try:
            content = read_workspace_file(self.root, ".lens/notes.md", 8192)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise HTTPException(
                422, "Use a regular workspace notes file of at most 8192 bytes"
            ) from exc
        try:
            return content.decode("utf-8-sig").strip() or None
        except UnicodeError as exc:
            raise HTTPException(422, "Save workspace notes as UTF-8") from exc

    def diagnose(self) -> WorkspaceDiagnosis:
        try:
            from lens_workspace import diagnose_workspace, scan_workspace
        except ImportError as exc:
            raise HTTPException(
                503, "Install the private workspace analysis package"
            ) from exc
        if not self._diagnosis_lock.acquire(blocking=False):
            raise HTTPException(429, "A workspace diagnosis is already running")
        try:
            workspace = scan_workspace(self.root)
            result = diagnose_workspace(workspace)
        except (OSError, ValueError) as exc:
            raise HTTPException(
                422, "Could not diagnose the configured workspace"
            ) from exc
        finally:
            self._diagnosis_lock.release()
        order = {"error": 0, "warning": 1, "info": 2}
        findings = sorted(result.diagnostics, key=lambda item: order[item.severity])
        issues = (*workspace.issues, *result.issues)
        return WorkspaceDiagnosis(
            diagnostics=[
                SourceDiagnostic.model_validate(item, from_attributes=True).model_copy(
                    update={
                        "fixable": bool(item.repair)
                        and item.code in {"DEP-004", "DEP-006"}
                    }
                )
                for item in findings[:200]
            ],
            issues=[f"{item.path}: {item.detail}" for item in issues[:200]],
            total_diagnostics=len(findings),
            total_issues=len(issues),
        )

    def observations(self, *, force: bool = False) -> "tuple[WorkspaceScan, CodeGraph]":
        try:
            from lens_workspace import extract_code_graph, scan_workspace
        except ImportError as exc:
            raise HTTPException(
                503, "Install the private workspace analysis package"
            ) from exc
        with self._lock:
            watch_revision = self._monitor.revision() if self._monitor else 0
            if force or self._cache is None or watch_revision != self._monitor_revision:
                try:
                    inventory = scan_workspace(self.root)
                    graph = extract_code_graph(inventory, cache=self._source_cache)
                except (OSError, ValueError) as exc:
                    raise HTTPException(
                        422, "Could not scan the configured workspace"
                    ) from exc
                self._cache = (inventory, graph)
                self._monitor_revision = watch_revision
                self._revision += 1
            return self._cache

    def overview(self, *, force: bool = False) -> WorkspaceOverview:
        with self._lock:
            inventory, _ = self.observations(force=force)
            revision = self._revision
        provider = self.generation_provider
        return WorkspaceOverview(
            label=self.root.name,
            files=len(inventory.files),
            revision=revision,
            generation_distro=self._generation_distro,
            generation_provider=(
                provider is not None and provider.maximum_turn_cost_microusd == 0
            ),
            packages=[
                WorkspacePackageInfo(
                    name=item.name,
                    path=item.path,
                    version=item.version,
                    dependencies=[dependency.name for dependency in item.dependencies],
                    build_types=[build.name for build in item.build_types],
                )
                for item in inventory.packages
            ],
            issues=[f"{issue.path}: {issue.detail}" for issue in inventory.issues],
        )

    def code_graph(self) -> WorkspaceCodeGraph:
        _, graph = self.observations()
        return WorkspaceCodeGraph(
            entities=list(graph.entities),
            issues=[f"{issue.path}: {issue.detail}" for issue in graph.issues],
        )

    def dependency_fix(self, request: DependencyFixRequest) -> DependencyFixPreview:
        try:
            from lens_workspace.authoring import PatchConflictError, PatchSafetyError
            from lens_workspace.dependency_fix import preview_dependency_fix
            from lens_workspace.scanner import scan_workspace
        except ImportError as exc:
            raise HTTPException(
                503, "Install the private workspace analysis package"
            ) from exc
        try:
            result = preview_dependency_fix(
                scan_workspace(self.root),
                request.code,
                request.file,
                request.line,
                request.col,
            )
        except PatchConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, ValueError) as exc:
            message = (
                str(exc)
                if isinstance(exc, PatchSafetyError)
                else "Could not read the selected workspace source"
            )
            raise HTTPException(422, message) from exc
        return DependencyFixPreview(
            digest=result.digest,
            files=[item.path for item in result.files],
            diff=result.diff,
        )

    def qos_fix(
        self, request: QosFixRequest, snapshot: Snapshot
    ) -> WorkspaceFixPreview:
        try:
            from lens_workspace.authoring import PatchConflictError, PatchSafetyError
            from lens_workspace.qos_fix import preview_qos_fix
            from lens_workspace.scanner import scan_workspace
        except ImportError as exc:
            raise HTTPException(
                503, "Install the private workspace analysis package"
            ) from exc
        try:
            result = preview_qos_fix(
                scan_workspace(self.root), snapshot, request.topic, request.subscriber
            )
        except PatchConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, ValueError) as exc:
            message = (
                str(exc)
                if isinstance(exc, PatchSafetyError)
                else "Could not read the selected workspace source"
            )
            raise HTTPException(422, message) from exc
        return WorkspaceFixPreview(
            digest=result.digest,
            files=[item.path for item in result.files],
            diff=result.diff,
        )

    def source(self, anchor: SourcePreviewRequest) -> WorkspaceSource:
        from lens_workspace._paths import read_workspace_file
        from lens_workspace.codegraph import MAX_SOURCE_BYTES

        with self._lock:
            self.observations()
            if anchor.revision != self._revision:
                raise HTTPException(409, "Source changed. Refresh the workspace.")
            analysis = self._source_cache.get(anchor.file)
            if analysis is None or not any(
                item.line == anchor.line and item.col == anchor.col
                for item in analysis.graph.entities
            ):
                raise HTTPException(404, "Source location is not indexed")
            try:
                content = read_workspace_file(self.root, anchor.file, MAX_SOURCE_BYTES)
            except (OSError, ValueError) as exc:
                raise HTTPException(
                    409, "Source changed. Refresh the workspace."
                ) from exc
            if sha256(content).digest() != analysis.digest:
                raise HTTPException(409, "Source changed. Refresh the workspace.")
        lines = content.decode("utf-8").split("\n")
        first_line = max(1, anchor.line - 4)
        return WorkspaceSource(
            first_line=first_line,
            lines=[
                line.rstrip("\r")[:500]
                for line in lines[first_line - 1 : anchor.line + 4]
            ],
        )

    def launch_graph(self) -> WorkspaceLaunchGraph:
        inventory, _ = self.observations()
        from lens_workspace.launch_graph import extract_launch_graph

        graph = extract_launch_graph(inventory)
        return WorkspaceLaunchGraph(
            nodes=[
                LaunchNodeInfo.model_validate(node, from_attributes=True)
                for node in graph.nodes[:200]
            ],
            issues=[f"{issue.path}: {issue.detail}" for issue in graph.issues[:200]],
            total_nodes=len(graph.nodes),
            total_issues=len(graph.issues),
        )

    def compare(self, snapshot: Snapshot) -> WorkspaceComparison:
        inventory, graph = self.observations()
        from lens_workspace import compare_runtime
        from lens_workspace.launch_sources import resolve_launch_sources

        result = compare_runtime(
            graph, snapshot, launch_sources=resolve_launch_sources(inventory)
        )
        return WorkspaceComparison(
            source=result.source_id,
            matched_nodes=[match.runtime_fqn for match in result.matches],
            code_only=[item.name for item in result.code_only],
            runtime_only=list(result.runtime_only),
            mismatches=[
                f"{item.file}:{item.line} {item.field} · {item.runtime_fqn}"
                for item in result.mismatches
            ],
            ambiguous=[item.code.name for item in result.ambiguities],
            matches=[
                WorkspaceNodeMatch.model_validate(item, from_attributes=True)
                for item in result.matches[:200]
            ],
            mismatch_details=[
                WorkspaceMismatch.model_validate(item, from_attributes=True)
                for item in result.mismatches[:200]
            ],
            rate_findings=list(result.rate_findings),
        )

    def scaffold(
        self,
        request: TemplateRequest | TemplatePrompt,
        *,
        verify: bool = False,
        review_origin: str | None = None,
    ) -> TemplatePreview:
        if verify and self._generation_distro is None:
            raise HTTPException(404, "Start the local server with --generation-distro")
        try:
            from lens_workspace.authoring import PatchSafetyError, preview_changes
            from lens_workspace.authoring_scaffold import (
                ScaffoldSpec,
                render_scaffold,
                with_workspace_conventions,
            )
            from lens_workspace.conventions import detect_workspace_conventions
            from lens_workspace.scanner import scan_workspace
        except ImportError as exc:
            raise HTTPException(503, "Install the private authoring package") from exc
        provider_prompt = (
            request.prompt
            if isinstance(request, TemplatePrompt) and request.use_provider
            else None
        )
        if provider_prompt is not None and review_origin is None:
            raise HTTPException(
                403, "Use the loopback dashboard for provider generation"
            )
        try:
            observed = detect_workspace_conventions(scan_workspace(self.root))
            result = None
            if provider_prompt is not None:
                from lens_workspace.scaffold_provider import draft_scaffold

                if self.generation_provider is None:
                    raise HTTPException(404, "No scaffold provider is configured")
                if not self._generation_lock.acquire(blocking=False):
                    raise HTTPException(409, "Another scaffold operation is running")
                try:
                    draft = draft_scaffold(
                        provider_prompt,
                        self.generation_provider,
                        self.root,
                        observed,
                        verify_distro=self._generation_distro if verify else None,
                    )
                finally:
                    self._generation_lock.release()
                spec, files, result = draft.spec, draft.files, draft.verification
            else:
                if isinstance(request, TemplatePrompt):
                    from lens_workspace.scaffold_intent import parse_scaffold_intent

                    spec = parse_scaffold_intent(request.prompt)
                else:
                    spec = ScaffoldSpec(
                        template=request.template,
                        package_name=request.name,
                        namespace=request.namespace,
                        language=request.language,
                        distro=request.distro,
                    )
                spec = with_workspace_conventions(spec, self.root, observed=observed)
                files = render_scaffold(spec)
            package = f"src/{spec.package_name}/package.xml" in files
            preview = preview_changes(self.root, files, guard_unchanged=True)
            conventions = TemplateConventions(
                language=observed.language,
                build_type=observed.build_type,
                python_naming=observed.python_naming,
                cpp_naming=observed.cpp_naming,
                parameter_naming=observed.parameter_naming,
                publisher_depth=observed.publisher_depth,
                test_layout=observed.test_layout,
                formatters=sorted(
                    {item.formatter for item in observed.formatter_configs}
                ),
                license_identifier=observed.license_header.identifier
                if observed.license_header
                else None,
            )
            if verify and self._generation_distro is not None:
                if result is None:
                    from lens_workspace.scaffold_verify import verify_scaffold

                    if not self._generation_lock.acquire(blocking=False):
                        raise HTTPException(
                            409, "Another scaffold verification is running"
                        )
                    try:
                        result = verify_scaffold(spec, self._generation_distro)
                    finally:
                        self._generation_lock.release()
                return VerifiedTemplatePreview(
                    digest=preview.digest,
                    files=[item.path for item in preview.files],
                    diff=preview.diff,
                    conventions=conventions,
                    apply_token=self._scaffold_review(preview, review_origin)
                    if result.passed
                    else None,
                    verification=TemplateVerification.model_validate(
                        result, from_attributes=True
                    ),
                )
        except PatchSafetyError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ImportError as exc:
            raise HTTPException(503, "Install the private authoring package") from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(422, "Could not preview this scaffold") from exc
        return TemplatePreview(
            digest=preview.digest,
            files=[item.path for item in preview.files],
            diff=preview.diff,
            conventions=conventions,
            apply_token=self._scaffold_review(preview, review_origin)
            if self._generation_distro is None or not package
            else None,
        )

    def _scaffold_review(
        self, preview: "PatchPreview", origin: str | None
    ) -> str | None:
        if not self.enable_writes or origin is None or not preview.files:
            return None
        token = token_hex(16)
        with self._lock:
            if len(self._scaffold_reviews) >= _REVIEW_LIMIT:
                del self._scaffold_reviews[next(iter(self._scaffold_reviews))]
            self._scaffold_reviews[token] = (
                origin,
                monotonic() + _REVIEW_TTL_S,
                preview,
            )
        return token

    def apply_scaffold(self, approval: ScaffoldApproval, origin: str) -> ScaffoldUndo:
        from lens_workspace.authoring import (
            PatchConflictError,
            PatchRecoveryError,
            apply_preview,
        )

        with self._lock:
            review = self._scaffold_reviews.get(approval.apply_token)
            if review is None or review[1] <= monotonic() or review[0] != origin:
                raise HTTPException(409, "Preview the scaffold again before applying")
            preview = review[2]
            if not compare_digest(approval.digest, preview.digest):
                raise HTTPException(
                    409, "The digest does not match the reviewed scaffold"
                )
            del self._scaffold_reviews[approval.apply_token]
        try:
            token = apply_preview(preview, expected_digest=approval.digest)
        except PatchConflictError as exc:
            raise HTTPException(409, "Workspace files changed after review") from exc
        except PatchRecoveryError as exc:
            raise HTTPException(500, str(exc)) from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "Could not apply the reviewed scaffold") from exc
        with self._lock:
            self._cache = None
        return ScaffoldUndo(undo_token=token, proof=self._undo_proof(token, origin))

    def _undo_proof(self, token: str, origin: str) -> str:
        return authenticate(
            self._undo_key, f"{token}\0{origin}".encode(), "sha256"
        ).hex()

    def undo_scaffold(self, receipt: ScaffoldUndo, origin: str) -> None:
        from lens_workspace.authoring import (
            PatchConflictError,
            PatchRecoveryError,
            undo_patch,
        )

        if not compare_digest(
            receipt.proof, self._undo_proof(receipt.undo_token, origin)
        ):
            raise HTTPException(403, "Use the dashboard that applied this scaffold")
        try:
            undo_patch(self.root, receipt.undo_token)
        except FileNotFoundError as exc:
            raise HTTPException(
                404, "The scaffold undo receipt is unavailable"
            ) from exc
        except PatchConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except PatchRecoveryError as exc:
            raise HTTPException(500, str(exc)) from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "Could not undo the scaffold") from exc
        with self._lock:
            self._cache = None

    def migrate(self, request: MigrationRequest) -> MigrationPreview:
        try:
            from lens_migrate import plan_migration
        except ImportError as exc:
            raise HTTPException(503, "Install the private migration package") from exc
        try:
            plan = plan_migration(self.root, request.from_distro, request.to_distro)
        except (OSError, ValueError) as exc:
            raise HTTPException(
                422, "Could not plan this distribution migration"
            ) from exc
        return MigrationPreview(
            from_distro=plan.from_distro,
            to_distro=plan.to_distro,
            findings=[
                MigrationFinding(
                    title=entry.title,
                    disposition=entry.disposition,
                    path=entry.path,
                    line=entry.line,
                    recommendation=entry.recommendation,
                    source_url=entry.source_url,
                )
                for entry in plan.findings
            ],
            diffs=[entry.diff for entry in plan.diffs],
            issues=[f"{entry.path}: {entry.detail}" for entry in plan.issues],
        )


def workspace_routes(
    api: APIRouter,
    workspace: WorkspaceService | None,
    graph: Callable[[str | None], Snapshot],
    *,
    authenticated: bool,
) -> None:
    def local_preview(request: Request) -> bool:
        if authenticated or request.url.hostname not in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            return False
        try:
            return (
                request.client is not None
                and ip_address(request.client.host).is_loopback
            )
        except ValueError:
            return False

    def available() -> WorkspaceService:
        if workspace is None:
            raise HTTPException(
                404,
                "Start the server with --workspace-root to enable workspace analysis",
            )
        return workspace

    @api.get("/workspace", operation_id="getWorkspace", tags=["workspace"])
    def overview(request: Request) -> WorkspaceOverview:
        result = available().overview()
        result.source_preview = local_preview(request)
        result.generation_provider &= result.source_preview
        return result

    @api.post("/workspace/scan", operation_id="scanWorkspace", tags=["workspace"])
    def scan(request: Request) -> WorkspaceOverview:
        check_origin(request, authenticated=authenticated)
        result = available().overview(force=True)
        result.source_preview = local_preview(request)
        result.generation_provider &= result.source_preview
        return result

    @api.post(
        "/workspace/diagnose", operation_id="diagnoseWorkspace", tags=["workspace"]
    )
    def diagnose(request: Request) -> WorkspaceDiagnosis:
        check_origin(request, authenticated=authenticated)
        return available().diagnose()

    @api.get(
        "/workspace/codegraph", operation_id="getWorkspaceCodeGraph", tags=["workspace"]
    )
    def code_graph() -> WorkspaceCodeGraph:
        return available().code_graph()

    @api.post(
        "/workspace/source", operation_id="getWorkspaceSource", tags=["workspace"]
    )
    def source_preview(
        anchor: SourcePreviewRequest, request: Request, response: Response
    ) -> WorkspaceSource:
        check_origin(request, authenticated=False)
        if not local_preview(request):
            raise HTTPException(
                403, "Use the loopback dashboard to preview workspace source"
            )
        result = available().source(anchor)
        response.headers["Cache-Control"] = "no-store"
        return result

    @api.post(
        "/workspace/fix/preview",
        operation_id="previewDependencyFix",
        tags=["workspace"],
    )
    def dependency_fix(
        body: DependencyFixRequest, request: Request, response: Response
    ) -> DependencyFixPreview:
        check_origin(request, authenticated=False)
        if not local_preview(request):
            raise HTTPException(
                403, "Use the loopback dashboard to preview a workspace fix"
            )
        result = available().dependency_fix(body)
        response.headers["Cache-Control"] = "no-store"
        return result

    @api.post(
        "/workspace/qos/preview", operation_id="previewQosFix", tags=["workspace"]
    )
    def qos_fix(
        body: QosFixRequest,
        request: Request,
        response: Response,
        source: str | None = None,
    ) -> WorkspaceFixPreview:
        check_origin(request, authenticated=False)
        if not local_preview(request):
            raise HTTPException(403, "Use the loopback dashboard to preview a QoS fix")
        result = available().qos_fix(body, graph(source))
        response.headers["Cache-Control"] = "no-store"
        return result

    @api.get(
        "/workspace/launch", operation_id="getWorkspaceLaunchGraph", tags=["workspace"]
    )
    def launch_graph() -> WorkspaceLaunchGraph:
        return available().launch_graph()

    @api.get("/workspace/diff", operation_id="getWorkspaceDiff", tags=["workspace"])
    def compare(source: str | None = None) -> WorkspaceComparison:
        return available().compare(graph(source))

    @api.post(
        "/workspace/scaffold/preview",
        operation_id="previewScaffold",
        tags=["workspace"],
    )
    def scaffold(
        template: TemplateRequest | TemplatePrompt, request: Request, response: Response
    ) -> TemplatePreview:
        check_origin(request, authenticated=authenticated)
        response.headers["Cache-Control"] = "no-store"
        origin = request.headers.get("origin") if local_preview(request) else None
        return available().scaffold(template, review_origin=origin)

    @api.post(
        "/workspace/scaffold/verify",
        operation_id="verifyScaffold",
        tags=["workspace"],
        response_model=VerifiedTemplatePreview,
    )
    def verify_scaffold(
        template: TemplateRequest | TemplatePrompt, request: Request, response: Response
    ) -> TemplatePreview:
        check_origin(request, authenticated=False)
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise HTTPException(
                403, "Use the loopback dashboard for scaffold verification"
            )
        response.headers["Cache-Control"] = "no-store"
        origin = request.headers.get("origin") if local_preview(request) else None
        return available().scaffold(template, verify=True, review_origin=origin)

    def writable(request: Request) -> WorkspaceService:
        check_origin(request, authenticated=False)
        if not local_preview(request):
            raise HTTPException(403, "Use the same-origin loopback dashboard")
        service = available()
        if not service.enable_writes:
            raise HTTPException(404, "Start the local server with --workspace-write")
        return service

    @api.post(
        "/workspace/scaffold/apply", operation_id="applyScaffold", tags=["workspace"]
    )
    def apply_scaffold(
        approval: ScaffoldApproval, request: Request, response: Response
    ) -> ScaffoldUndo:
        workspace = writable(request)
        response.headers["Cache-Control"] = "no-store"
        return workspace.apply_scaffold(approval, request.headers["origin"])

    @api.post(
        "/workspace/scaffold/undo",
        operation_id="undoScaffold",
        tags=["workspace"],
        status_code=204,
    )
    def undo_scaffold(receipt: ScaffoldUndo, request: Request) -> Response:
        writable(request).undo_scaffold(receipt, request.headers["origin"])
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @api.post(
        "/workspace/migrate/plan", operation_id="planMigration", tags=["workspace"]
    )
    def migrate(migration: MigrationRequest, request: Request) -> MigrationPreview:
        check_origin(request, authenticated=authenticated)
        return available().migrate(migration)
