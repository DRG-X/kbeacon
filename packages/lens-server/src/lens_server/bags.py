"""Local, opt-in indexing of bags below an approved filesystem root."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, RLock
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from lens_core.bag_query import Aggregation
from lens_core.models import Contract, Finding
from pydantic import Field

from lens_server.bag_comparison import BagComparisonRequest, BagComparisonResponse
from lens_server.bag_questions import BagQueryEvidence, BagQuestion, BagQuestionAnswer
from lens_server.control import check_origin

if TYPE_CHECKING:
    from lens_bags import IndexedBag, IndexProgress

_TopicName = Annotated[str, Field(min_length=1, max_length=256)]
_ExpectedTopics = Annotated[
    list[_TopicName] | None,
    Query(max_length=128, description="Repeat for every explicitly expected topic."),
]
_NumericSelector = Annotated[str, Field(min_length=4, max_length=1256)]
_ExpectedVariation = Annotated[
    list[_NumericSelector] | None,
    Query(max_length=64, description="Repeat for numeric fields expected to vary."),
]
_ReferenceBagId = Annotated[
    str | None,
    Query(
        pattern=r"^[0-9a-f]{64}$", description="Indexed known-good bag in this session."
    ),
]


class BagRequest(Contract):
    path: str = Field(min_length=1, max_length=4096)
    ros_distro: str | None = Field(default=None, max_length=64)


_SliceField = Annotated[
    str, Field(max_length=1256, pattern=r"^(?:/[a-zA-Z_][a-zA-Z0-9_]*)+:[a-zA-Z_]")
]
_TimestampNs = Annotated[str, Field(pattern=r"^[0-9]{1,19}$")]


class BagSliceRequest(Contract):
    field: _SliceField
    format: Literal["csv", "parquet"] = "csv"
    start_ns: _TimestampNs | None = None
    end_ns: _TimestampNs | None = None


class BagJob(Contract):
    id: str
    state: Literal["queued", "reading", "finalizing", "complete", "cancelled", "failed"]
    messages: int = 0
    bag_id: str | None = None
    problem: str | None = None


class BagTopicSummary(Contract):
    name: str
    type: str
    count: int
    rate_hz: float | None
    gap_count: int
    payload_bytes: int


class BagOverview(Contract):
    id: str
    storage: Literal["mcap", "sqlite3"]
    label: str
    duration_s: float
    size_bytes: int
    start_ns: str
    end_ns: str
    topics: list[BagTopicSummary]
    issues: list[str]


class BagBin(Contract):
    start_ns: str
    end_ns: str
    count: int


class BagLogErrorQuery(Contract):
    start_ns: _TimestampNs | None = None
    end_ns: _TimestampNs | None = None
    limit: int = Field(default=100, ge=1, le=100)


class BagLogErrorMarker(Contract):
    timestamp_ns: str
    level: Literal["error", "fatal"]
    logger: str
    message: str


class BagLogErrors(Contract):
    markers: list[BagLogErrorMarker]
    truncated: bool


class BagPoint(Contract):
    timestamp_ns: str
    value: float


class BagFindingRange(Contract):
    topic: str | None
    start_ns: str
    end_ns: str


class BagFinding(Finding):
    timeline: BagFindingRange | None = None

    @classmethod
    def from_finding(cls, finding: Finding) -> BagFinding:
        timeline = None
        for evidence in finding.evidence:
            if evidence.kind != "bag_range" or not isinstance(evidence.payload, dict):
                continue
            start = evidence.payload.get("start_ns")
            end = evidence.payload.get("end_ns")
            if type(start) is int and type(end) is int and 0 <= start <= end:
                topic = evidence.payload.get("topic")
                timeline = BagFindingRange(
                    topic=topic if isinstance(topic, str) else None,
                    start_ns=str(start),
                    end_ns=str(end),
                )
                break
        return cls(**finding.model_dump(), timeline=timeline)


@dataclass
class _Work:
    job: BagJob
    cancel: Event = field(default_factory=Event)


class BagService:
    def __init__(self, root: Path, cache: Path) -> None:
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Bag root must be a directory")
        self.cache = cache
        self._lock = RLock()
        self._comparison = Lock()
        self._pdf_export = Lock()
        self._slice_export = Lock()
        self._steps: OrderedDict[str, _Work] = OrderedDict()
        self._bags: OrderedDict[str, IndexedBag] = OrderedDict()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lens-bag")

    def close(self) -> None:
        with self._lock:
            for work in self._steps.values():
                work.cancel.set()
        self._pool.shutdown(wait=True, cancel_futures=True)

    def browse(self) -> list[BagOverview]:
        with self._lock:
            indexed = list(self._bags.values())
        return [self.overview(item) for item in indexed]

    def submit(self, request: BagRequest) -> BagJob:
        relative = Path(request.path)
        if relative.is_absolute() or ".." in relative.parts or "\x00" in request.path:
            raise HTTPException(
                400, "Use a relative path inside the configured bag root"
            )
        try:
            path = (self.root / relative).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise HTTPException(404, "Bag path not found") from exc
        if path == self.root or not path.is_relative_to(self.root):
            raise HTTPException(400, "Select a bag inside the configured bag root")
        with self._lock:
            active = sum(
                work.job.state in {"queued", "reading", "finalizing"}
                for work in self._steps.values()
            )
            if active >= 4:
                raise HTTPException(429, "The bag indexing queue is full")
            if len(self._steps) >= 32:
                expired = next(
                    key
                    for key, value in self._steps.items()
                    if value.job.state in {"complete", "cancelled", "failed"}
                )
                del self._steps[expired]
            job = BagJob(id=uuid4().hex, state="queued")
            work = _Work(job)
            self._steps[job.id] = work
            self._pool.submit(self._execute, work, path, request.ros_distro)
            return job

    def _execute(self, work: _Work, path: Path, distro: str | None) -> None:
        def update(progress: IndexProgress) -> None:
            with self._lock:
                if progress.stage != "complete":
                    work.job = work.job.model_copy(
                        update={"state": progress.stage, "messages": progress.messages}
                    )
                else:
                    work.job = work.job.model_copy(
                        update={"messages": progress.messages}
                    )

        try:
            from lens_bags import BagIntegrityError, IndexCancelled, index_bag
        except ImportError:
            with self._lock:
                work.job = work.job.model_copy(
                    update={
                        "state": "failed",
                        "problem": "Install the private bag analysis package",
                    }
                )
            return
        try:
            if work.cancel.is_set():
                raise IndexCancelled("Cancelled before indexing")
            result = index_bag(
                path,
                self.cache,
                ros_distro=distro,
                on_progress=update,
                is_cancelled=work.cancel.is_set,
            )
            with self._lock:
                if work.cancel.is_set():
                    work.job = work.job.model_copy(update={"state": "cancelled"})
                    return
                self._bags[result.bag_id] = result
                self._bags.move_to_end(result.bag_id)
                if len(self._bags) > 16:
                    self._bags.popitem(last=False)
                work.job = work.job.model_copy(
                    update={"state": "complete", "bag_id": result.bag_id}
                )
        except IndexCancelled:
            with self._lock:
                work.job = work.job.model_copy(update={"state": "cancelled"})
        except BagIntegrityError as exc:
            with self._lock:
                work.job = work.job.model_copy(
                    update={"state": "failed", "problem": exc.problem}
                )
        except Exception as exc:
            with self._lock:
                work.job = work.job.model_copy(
                    update={
                        "state": "failed",
                        "problem": f"The indexer could not read or cache this bag ({type(exc).__name__})",
                    }
                )

    def status(self, job_id: str, *, cancel: bool = False) -> BagJob:
        with self._lock:
            if (work := self._steps.get(job_id)) is None:
                raise HTTPException(404, "Indexing job not found")
            if cancel and work.job.state in {"queued", "reading", "finalizing"}:
                work.cancel.set()
            return work.job

    def bag(self, bag_id: str) -> IndexedBag:
        with self._lock:
            if (result := self._bags.get(bag_id)) is None:
                raise HTTPException(404, "Bag is not indexed in this session")
            return result

    def compare(self, request: BagComparisonRequest) -> BagComparisonResponse:
        from lens_bags import compare_bags

        def time(value: str | None) -> int | None:
            return None if value is None else int(value)

        baseline = self.bag(request.baseline_bag_id)
        candidate = self.bag(request.candidate_bag_id)
        if not self._comparison.acquire(blocking=False):
            raise HTTPException(429, "Another recording comparison is running")
        try:
            result = compare_bags(
                baseline,
                candidate,
                baseline_anchor_ns=time(request.baseline_anchor_ns),
                candidate_anchor_ns=time(request.candidate_anchor_ns),
                start_ns=time(request.start_ns),
                end_ns=time(request.end_ns),
                fields=request.fields,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            self._comparison.release()
        return BagComparisonResponse.model_validate(result.model_dump())

    def pdf_report(
        self,
        bag_id: str,
        *,
        expected_topics: set[str],
        expected_variation: Collection[str] = (),
        use_sim_time: bool,
    ) -> bytes:
        from lens_bags.report_pdf import export_pdf_report

        bag = self.bag(bag_id)
        if not self._pdf_export.acquire(blocking=False):
            raise HTTPException(429, "Another recording PDF is rendering")
        try:
            with TemporaryDirectory(prefix="roslens-bag-report-") as directory:
                output = Path(directory) / "incident.pdf"
                export_pdf_report(
                    bag,
                    output,
                    expected_topics=expected_topics,
                    expected_variation=expected_variation,
                    use_sim_time=use_sim_time,
                )
                return output.read_bytes()
        finally:
            self._pdf_export.release()

    def numeric_export(self, bag_id: str, request: BagSliceRequest) -> bytes:
        from lens_bags import export_slice

        bag = self.bag(bag_id)
        if not self._slice_export.acquire(blocking=False):
            raise HTTPException(429, "Another recording slice is exporting")
        try:
            with TemporaryDirectory(prefix="roslens-bag-slice-") as directory:
                output = Path(directory) / f"slice.{request.format}"
                export_slice(
                    bag,
                    output,
                    fields=[request.field],
                    start_ns=int(request.start_ns)
                    if request.start_ns is not None
                    else None,
                    end_ns=int(request.end_ns) if request.end_ns is not None else None,
                    format=request.format,
                    maximum_rows=100_000,
                )
                with output.open("rb") as stream:
                    maximum = 16 * 1024 * 1024
                    content = stream.read(maximum + 1)
                if len(content) > maximum:
                    raise HTTPException(
                        413, "The slice exceeds 16 MiB. Select a narrower time range."
                    )
                return content
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            self._slice_export.release()

    @staticmethod
    def overview(indexed: IndexedBag) -> BagOverview:
        summary = indexed.summary()
        bag = summary.bag
        return BagOverview(
            id=bag.bag_id,
            label=Path(bag.path).name,
            storage=summary.storage,
            duration_s=bag.duration_s,
            size_bytes=bag.size_bytes,
            start_ns=str(bag.start_ns),
            end_ns=str(bag.end_ns),
            issues=summary.issues,
            topics=[
                BagTopicSummary(
                    name=item.name,
                    type=item.type,
                    count=item.count,
                    rate_hz=item.rate_hz,
                    gap_count=item.gap_count,
                    payload_bytes=item.payload_bytes,
                )
                for item in summary.topics
            ],
        )


def bag_routes(
    api: APIRouter, service: BagService | None, *, authenticated: bool
) -> None:
    def available() -> BagService:
        if service is None:
            raise HTTPException(
                404, "Start the server with --bag-root to enable bag analysis"
            )
        return service

    def diagnostic_topics(
        explicit: list[str] | None,
        reference_bag_id: str | None,
    ) -> set[str]:
        expected = set(explicit or ())
        if reference_bag_id is not None:
            reference = available().bag(reference_bag_id)
            expected.update(
                topic.name for topic in reference.summary().topics if topic.count
            )
        return expected

    @api.get("/bags", operation_id="listBags", tags=["bags"])
    def list_bags() -> list[BagOverview]:
        return available().browse()

    @api.post("/bags", operation_id="indexBag", tags=["bags"], status_code=202)
    def index_bag(request: Request, bag: BagRequest) -> BagJob:
        check_origin(request, authenticated=authenticated)
        return available().submit(bag)

    @api.post("/bags/compare", operation_id="compareBags", tags=["bags"])
    def compare(
        request: Request, comparison: BagComparisonRequest
    ) -> BagComparisonResponse:
        check_origin(request, authenticated=authenticated)
        return available().compare(comparison)

    @api.get("/jobs/{job_id}", operation_id="getJob", tags=["bags"])
    def get_job(job_id: str) -> BagJob:
        return available().status(job_id)

    @api.post("/jobs/{job_id}/cancel", operation_id="cancelJob", tags=["bags"])
    def cancel_job(job_id: str, request: Request) -> BagJob:
        check_origin(request, authenticated=authenticated)
        return available().status(job_id, cancel=True)

    @api.get("/bags/{bag_id}/summary", operation_id="getBagSummary", tags=["bags"])
    def summary(bag_id: str) -> BagOverview:
        current = available()
        return current.overview(current.bag(bag_id))

    @api.get("/bags/{bag_id}/timeline", operation_id="getBagTimeline", tags=["bags"])
    def timeline(
        bag_id: str,
        topic: str,
        start_ns: str | None = None,
        end_ns: str | None = None,
        bins: int = 90,
    ) -> list[BagBin]:
        bag = available().bag(bag_id)
        try:
            rows = bag.timeline(
                topic,
                start_ns=int(start_ns) if start_ns is not None else None,
                end_ns=int(end_ns) if end_ns is not None else None,
                max_bins=bins,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return [
            BagBin(
                start_ns=str(item.start_ns), end_ns=str(item.end_ns), count=item.count
            )
            for item in rows
        ]

    @api.post(
        "/bags/{bag_id}/log-errors", operation_id="getBagLogErrors", tags=["bags"]
    )
    def log_errors(
        bag_id: str,
        selection: BagLogErrorQuery,
        request: Request,
        response: Response,
    ) -> BagLogErrors:
        check_origin(request, authenticated=authenticated)
        try:
            markers, truncated = (
                available()
                .bag(bag_id)
                .log_errors(
                    start_ns=int(selection.start_ns)
                    if selection.start_ns is not None
                    else None,
                    end_ns=int(selection.end_ns)
                    if selection.end_ns is not None
                    else None,
                    limit=selection.limit,
                )
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        response.headers["cache-control"] = "no-store"
        return BagLogErrors(
            markers=[
                BagLogErrorMarker(
                    timestamp_ns=str(marker.timestamp_ns),
                    level=marker.level,
                    logger=marker.logger,
                    message=marker.message,
                )
                for marker in markers
            ],
            truncated=truncated,
        )

    @api.get("/bags/{bag_id}/series", operation_id="getBagSeries", tags=["bags"])
    def series(
        bag_id: str,
        field: str,
        start_ns: str | None = None,
        end_ns: str | None = None,
        points: int = 2000,
    ) -> list[BagPoint]:
        try:
            rows = (
                available()
                .bag(bag_id)
                .series(
                    field,
                    start_ns=int(start_ns) if start_ns is not None else None,
                    end_ns=int(end_ns) if end_ns is not None else None,
                    max_points=points,
                )
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return [
            BagPoint(timestamp_ns=str(item.timestamp_ns), value=item.value)
            for item in rows
        ]

    @api.get("/bags/{bag_id}/query", operation_id="getBagMetric", tags=["bags"])
    def query(
        bag_id: str,
        aggregation: Aggregation,
        topic: Annotated[str, Query(min_length=1, max_length=256)],
        field: Annotated[str | None, Query(min_length=1, max_length=1000)] = None,
        start_ns: Annotated[str | None, Query(pattern=r"^[0-9]{1,19}$")] = None,
        end_ns: Annotated[str | None, Query(pattern=r"^[0-9]{1,19}$")] = None,
    ) -> BagQueryEvidence:
        bag = available().bag(bag_id)
        from lens_bags import BagQuery, bag_query

        try:
            result = bag_query(
                bag,
                BagQuery(
                    aggregation=aggregation,
                    topic=topic,
                    field=field,
                    start_ns=None if start_ns is None else int(start_ns),
                    end_ns=None if end_ns is None else int(end_ns),
                ),
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return BagQueryEvidence.from_result(result)

    @api.get("/bags/{bag_id}/findings", operation_id="getBagFindings", tags=["bags"])
    def findings(
        bag_id: str,
        expected_topic: _ExpectedTopics = None,
        expected_vary: _ExpectedVariation = None,
        reference_bag_id: _ReferenceBagId = None,
        use_sim_time: bool = False,
    ) -> list[BagFinding]:
        try:
            findings = (
                available()
                .bag(bag_id)
                .findings(
                    expected_topics=diagnostic_topics(expected_topic, reference_bag_id),
                    expected_variation=expected_vary or [],
                    use_sim_time=use_sim_time,
                )
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return [BagFinding.from_finding(finding) for finding in findings]

    @api.post("/bags/{bag_id}/questions", operation_id="askBagQuestion", tags=["bags"])
    def ask_question(
        bag_id: str, request: Request, body: BagQuestion
    ) -> BagQuestionAnswer:
        check_origin(request, authenticated=authenticated)
        bag = available().bag(bag_id)
        from lens_bags import answer_bag_question

        return BagQuestionAnswer.from_answer(answer_bag_question(bag, body.question))

    @api.post("/bags/{bag_id}/report", operation_id="reportBag", tags=["bags"])
    def report(
        bag_id: str,
        request: Request,
        format: Literal["html", "markdown", "pdf"] = "html",
        expected_topic: _ExpectedTopics = None,
        expected_vary: _ExpectedVariation = None,
        reference_bag_id: _ReferenceBagId = None,
        use_sim_time: bool = False,
    ) -> Response:
        try:
            if format == "pdf":
                check_origin(request, authenticated=authenticated)
                return Response(
                    available().pdf_report(
                        bag_id,
                        expected_topics=diagnostic_topics(
                            expected_topic, reference_bag_id
                        ),
                        expected_variation=expected_vary or [],
                        use_sim_time=use_sim_time,
                    ),
                    media_type="application/pdf",
                    headers={
                        "Content-Disposition": 'attachment; filename="roslens-bag-report.pdf"'
                    },
                )
            body = (
                available()
                .bag(bag_id)
                .report(
                    format,
                    expected_topics=diagnostic_topics(expected_topic, reference_bag_id),
                    expected_variation=expected_vary or [],
                    use_sim_time=use_sim_time,
                )
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        content_type = "text/html" if format == "html" else "text/markdown"
        return Response(
            body,
            media_type=content_type,
            headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"
            },
        )

    @api.post(
        "/bags/{bag_id}/slice",
        operation_id="exportBagSlice",
        tags=["bags"],
        response_class=Response,
        responses={
            200: {
                "content": {
                    "text/csv": {"schema": {"type": "string", "format": "binary"}},
                    "application/vnd.apache.parquet": {
                        "schema": {"type": "string", "format": "binary"}
                    },
                }
            }
        },
    )
    def slice_export(bag_id: str, request: Request, body: BagSliceRequest) -> Response:
        check_origin(request, authenticated=authenticated)
        return Response(
            available().numeric_export(bag_id, body),
            media_type="text/csv"
            if body.format == "csv"
            else "application/vnd.apache.parquet",
            headers={
                "Content-Disposition": f'attachment; filename="roslens-bag-slice.{body.format}"',
                "Cache-Control": "no-store",
            },
        )
