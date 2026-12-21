"""Replay observed bag messages through shared live statistics and rules."""

from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO, Literal

from lens_core.metrics import WINDOW_SECONDS, TopicMeasurements
from lens_core.models import (
    Contract,
    Evidence,
    Finding,
    HeaderSample,
    LogEntry,
    Snapshot,
    TfSnapshot,
    Topic,
)
from lens_core.rules import evaluate_snapshot
from lens_core.rules.context import LogSignature, RuleConfig
from lens_core.tf_collector import TF_TOPICS
from pydantic import ValidationError

from lens_bags.index import IndexCancelled, IndexedBag, _connect
from lens_bags.messages import HeaderReader
from lens_bags.reader import BagError, BagMessage, read_records
from lens_bags.replay_tf import TF_MESSAGE, RecordedTransforms
from lens_bags.rosout import RosoutReader

_SECOND = 1_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_SUPPORTED_RULES = {
    "PERF-001",
    "PERF-002",
    "PERF-004",
    "TIME-004",
    "LOG-001",
    "LOG-002",
}
_BAG_TF_RULES = {"TF-001", "TF-003", "TF-004", "TF-005", "TF-006", "TF-007", "TF-010"}
_COMPANION_RULES = {
    *(f"GRAPH-{index:03d}" for index in range(1, 10)),
    "QOS-001",
    "QOS-002",
    "QOS-003",
    "QOS-004",
    "QOS-006",
    "QOS-008",
    "TIME-001",
    "TIME-002",
    "TF-001",
    "TF-002",
    "TF-003",
    "TF-004",
    "TF-005",
    "TF-006",
    "TF-007",
    "TF-009",
    "TF-010",
}
_GRAPH_EVIDENCE = ("endpoint_graph", "tf_history", "node_clock_domains")
_MAX_CAPTURE_LINE_BYTES = 8 * 1024 * 1024
_MAX_CAPTURE_BYTES = 128 * 1024 * 1024


class ReplayFrame(Contract):
    timestamp_ns: int
    snapshot: Snapshot
    findings: list[Finding]
    missing_evidence: list[str]
    skipped_out_of_order: int
    unreadable_rosout_messages: int


@dataclass(slots=True)
class _Topic:
    measurements: TopicMeasurements
    types: set[str] = field(default_factory=set)


def _datetime(timestamp_ns: int) -> datetime:
    return _EPOCH + timedelta(microseconds=timestamp_ns // 1_000)


def _timestamp_ns(timestamp: datetime) -> int:
    elapsed = timestamp - _EPOCH
    return (
        elapsed.days * 86_400 + elapsed.seconds
    ) * _SECOND + elapsed.microseconds * 1_000


def _graph_records(
    stream: BinaryIO, check_cancelled: Callable[[], None]
) -> Iterator[tuple[int, Snapshot]]:
    previous = -1
    origin = None
    total_bytes = 0
    line_number = 0
    while raw := stream.readline(_MAX_CAPTURE_LINE_BYTES + 1):
        check_cancelled()
        line_number += 1
        total_bytes += len(raw)
        if len(raw) > _MAX_CAPTURE_LINE_BYTES or total_bytes > _MAX_CAPTURE_BYTES:
            raise BagError("Graph capture exceeds the replay size limit")
        if not raw.strip():
            continue
        try:
            snapshot = Snapshot.model_validate_json(raw)
        except ValidationError as exc:
            raise BagError(f"Invalid graph snapshot at line {line_number}") from exc
        timestamp = _timestamp_ns(snapshot.ts)
        if not previous < timestamp < 2**63:
            raise BagError("Graph capture timestamps must increase in UTC order")
        identity = (
            snapshot.source_id,
            snapshot.ros_distro,
            snapshot.rmw,
            snapshot.domain_id,
        )
        if origin is not None and identity != origin:
            raise BagError(
                "Graph capture must contain one observed source and ROS environment"
            )
        origin, previous = identity, timestamp
        yield timestamp, snapshot
    if origin is None:
        raise BagError("Graph capture contains no snapshots")


class _CompanionGraph:
    def __init__(
        self, records: Iterator[tuple[int, Snapshot]], max_age_ns: int
    ) -> None:
        self.records = records
        self.max_age_ns = max_age_ns
        self.latest: tuple[int, Snapshot] | None = None
        self.following = next(self.records, None)

    def at(self, tick: int) -> tuple[int, Snapshot] | None:
        while self.following is not None and self.following[0] <= tick:
            self.latest = self.following
            self.following = next(self.records, None)
        if self.latest is not None and tick - self.latest[0] <= self.max_age_ns:
            return self.latest
        return None

    def validate_remaining(self) -> None:
        for _ in self.records:
            pass


class _ReplayState:
    def __init__(
        self,
        bag: IndexedBag,
        start: int,
        settings: RuleConfig,
        use_log_time_as_header_clock: bool,
        log_signatures: tuple[LogSignature, ...],
    ) -> None:
        self.bag = bag
        self.start = start
        self.settings = settings
        self.use_log_time_as_header_clock = use_log_time_as_header_clock
        self.log_signatures = log_signatures
        self.topics: dict[str, _Topic] = {}
        self.transforms = RecordedTransforms(bag.ros_distro, bag.workspace)
        self.header_reader = HeaderReader(bag.ros_distro)
        self.logs: deque[LogEntry] = deque(maxlen=5_000)
        self.rosout = RosoutReader(bag.ros_distro, bag.workspace)
        self.rosout_coverage = False
        self.rosout_truncated = False
        self.unreadable_rosout = 0
        self.was_out_of_order = 0
        self.last_message = start

    def consume(self, record: BagMessage) -> None:
        if record.log_ns < self.last_message:
            self.was_out_of_order += 1
            if record.channel.topic in TF_TOPICS:
                self.transforms.incomplete = True
            return
        self.last_message = record.log_ns
        channel = record.channel
        arrival = (record.log_ns - self.start) / _SECOND
        if channel.topic not in self.topics:
            self.topics[channel.topic] = _Topic(TopicMeasurements(arrival))
        topic = self.topics[channel.topic]
        topic.types.add(channel.msgtype)
        if len(topic.types) == 1:
            topic.measurements.receive(arrival, len(record.data))
            header = self.header_reader.timestamp(channel, record.data)
            if header is not None:
                topic.measurements.headers.append(
                    (
                        arrival,
                        HeaderSample(
                            stamp_ns=header,
                            clock_ns=record.log_ns
                            if self.use_log_time_as_header_clock
                            else None,
                        ),
                    )
                )
        if RosoutReader.supports(channel):
            self._consume_rosout(record)
        elif channel.topic in TF_TOPICS:
            self.transforms.receive(record, arrival)

    def _consume_rosout(self, record: BagMessage) -> None:
        message = self.rosout.read(record)
        if message is None:
            self.unreadable_rosout += 1
            return
        entry = LogEntry(
            ts=_datetime(record.log_ns),
            node=message.logger,
            level=message.level,
            message=message.message,
        )
        self.rosout_coverage = True
        self._trim_logs(entry.ts)
        if len(self.logs) == self.logs.maxlen:
            self.rosout_truncated = True
        self.logs.append(entry)

    def _trim_logs(self, stamp: datetime) -> None:
        seconds = max(
            self.settings.log_window_s, self.settings.log_signature_window_s, 0
        )
        cutoff = stamp - timedelta(seconds=seconds)
        while self.logs and self.logs[0].ts <= cutoff:
            self.logs.popleft()

    def frame(
        self, timestamp_ns: int, companion: tuple[int, Snapshot] | None = None
    ) -> ReplayFrame:
        stamp = _datetime(timestamp_ns)
        now = (timestamp_ns - self.start) / _SECOND
        mode: Literal["header_latency", "rate_only"] = (
            "header_latency" if self.use_log_time_as_header_clock else "rate_only"
        )
        topics = []
        missing = (
            list(_GRAPH_EVIDENCE) if companion is None else ["bag_header_frame_ids"]
        )
        for name, state in sorted(self.topics.items()):
            types = sorted(state.types)
            if len(types) == 1:
                windows = [
                    state.measurements.stats(
                        name,
                        mode,
                        seconds=seconds,
                        now=now,
                        stamp=stamp,
                        # Subtract before conversion so the same nanosecond
                        # maps to the same float as in consume().
                        inclusive_start=(timestamp_ns - self.start - seconds * _SECOND)
                        / _SECOND,
                    )
                    for seconds in WINDOW_SECONDS
                ]
                topics.append(
                    Topic(name=name, types=types, stats=windows[1], windows=windows)
                )
            else:
                topics.append(Topic(name=name, types=types))
                missing.append(f"unambiguous_topic_type:{name}")
        if not self.rosout_coverage:
            missing.append("rosout")
        elif self.rosout_truncated:
            missing.append("complete_rosout_window")
        if not self.use_log_time_as_header_clock:
            missing.append("header_clock")
        if self.was_out_of_order:
            missing.append("out_of_order_samples")
        observed_tf = {
            name
            for name in TF_TOPICS
            if name in self.topics and self.topics[name].types == {TF_MESSAGE}
        }
        transforms = (
            self.transforms.reader.snapshot(
                now,
                lambda _: timestamp_ns if self.use_log_time_as_header_clock else None,
                observed_tf,
            )
            if companion is None
            else TfSnapshot()
        )
        if companion is None:
            if transforms.frames:
                missing.remove("tf_history")
                missing.append("bag_header_frame_ids")
                if not self.use_log_time_as_header_clock:
                    missing.append("transform_clock")
            if self.transforms.incomplete:
                missing.append("complete_tf_history")
        self._trim_logs(stamp)
        snapshot = Snapshot(
            source_id=self.bag.bag_id,
            ts=stamp,
            ros_distro=self.bag.ros_distro or "unknown",
            rmw="unknown",
            domain_id=0,
            env={"source": "bag_replay", "domain_id_known": False},
            topics=topics,
            logs=list(self.logs),
            tf=transforms,
        )
        found = evaluate_snapshot(
            snapshot, settings=self.settings, log_signatures=self.log_signatures
        )
        findings = [
            self._with_recorded_range(item, timestamp_ns)
            for item in found
            if item.rule_id in _SUPPORTED_RULES
            or (
                companion is None
                and (item.rule_id in _BAG_TF_RULES or item.rule_id == "TF-009")
            )
        ]
        if companion is not None:
            graph_ns, graph = companion
            graph = graph.model_copy(deep=True)
            provenance = {
                "source_id": graph.source_id,
                "timestamp_ns": str(graph_ns),
                "age_ns": timestamp_ns - graph_ns,
                "ros_distro": graph.ros_distro,
                "rmw": graph.rmw,
                "domain_id": graph.domain_id,
            }
            snapshot = snapshot.model_copy(
                update={
                    "ros_distro": graph.ros_distro,
                    "rmw": graph.rmw,
                    "domain_id": graph.domain_id,
                    "env": {
                        **snapshot.env,
                        "domain_id_known": graph.env.get("domain_id_known", True),
                        "graph_capture": provenance,
                    },
                    "nodes": graph.nodes,
                    "services": graph.services,
                    "actions": graph.actions,
                    "tf": graph.tf,
                    "clock": graph.clock,
                    "observations": graph.observations,
                }
            )
            # Use the companion's actual observation time and measurements for
            # graph-only rules. The recording's data windows remain independent.
            graph_findings = evaluate_snapshot(
                graph.model_copy(update={"source_id": self.bag.bag_id}),
                settings=self.settings,
            )
            for item in graph_findings:
                if item.rule_id in _COMPANION_RULES:
                    evidence = Evidence(
                        id=f"{item.id}-graph-capture",
                        kind="table",
                        payload=provenance,
                    )
                    findings.append(
                        item.model_copy(update={"evidence": [*item.evidence, evidence]})
                    )
        return ReplayFrame(
            timestamp_ns=timestamp_ns,
            snapshot=snapshot,
            findings=findings,
            missing_evidence=missing,
            skipped_out_of_order=self.was_out_of_order,
            unreadable_rosout_messages=self.unreadable_rosout,
        )

    def _with_recorded_range(self, finding: Finding, timestamp_ns: int) -> Finding:
        if finding.rule_id in _BAG_TF_RULES:
            start_ns = self.start
            topic = None
        elif finding.category == "logs":
            duration = (
                self.settings.log_signature_window_s
                if finding.rule_id == "LOG-001"
                else self.settings.log_window_s
            )
            start_ns = max(self.start, timestamp_ns - int(duration * _SECOND))
            topic = "/rosout"
        else:
            start_ns = max(self.start, timestamp_ns - int(WINDOW_SECONDS[1] * _SECOND))
            topic = finding.entities[0] if finding.entities else None
        evidence = Evidence(
            id=f"{finding.id}-bag-range",
            kind="bag_range",
            payload={
                "bag_id": self.bag.bag_id,
                "topic": topic,
                "start_ns": start_ns,
                "end_ns": timestamp_ns - 1,
            },
        )
        return finding.model_copy(update={"evidence": [*finding.evidence, evidence]})


def replay_bag(
    bag: IndexedBag,
    *,
    start_ns: int | None = None,
    end_ns: int | None = None,
    step_ns: int = _SECOND,
    topics: Sequence[str] | None = None,
    settings: RuleConfig | None = None,
    use_log_time_as_header_clock: bool = False,
    log_signatures: tuple[LogSignature, ...] = (),
    graph_capture: str | Path | None = None,
    graph_max_age_ns: int = 2 * _SECOND,
    is_cancelled: Callable[[], bool] | None = None,
) -> Iterator[ReplayFrame]:
    """Yield simulated observation ticks using a half-open recorded time range.

    Frames use the shared TopicMeasurements and rule engine. A companion graph
    capture takes v1 Snapshot JSONL on the recording's UTC log time base. Only
    the latest nonfuture observation inside the freshness window contributes
    graph, clock, and transform evidence.
    Records that arrive after the simulated clock advanced past them are counted
    as skipped, and log/header calculations use recorded receipt times.
    """
    if step_ns < 1_000_000:
        raise BagError("Replay steps must be at least one millisecond")
    if type(graph_max_age_ns) is not int or not 1 <= graph_max_age_ns <= 60 * _SECOND:
        raise BagError("Graph freshness must be between one nanosecond and 60 seconds")
    companion_path = Path(graph_capture) if graph_capture is not None else None
    if companion_path is not None and not companion_path.is_file():
        raise BagError("Graph capture must be a local JSON Lines file")
    if isinstance(topics, str):
        raise BagError("Pass replay topics as a sequence of topic names")
    selected = set(topics) if topics is not None else None
    if selected is not None and not selected:
        raise BagError("Select at least one topic for replay")
    settings = settings or RuleConfig()

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise IndexCancelled("Bag replay cancelled")

    check_cancelled()
    bag._check_source()
    with _connect(bag.index_path, read_only=True) as db:
        start, end = bag._range(db, start_ns, end_ns)
    if (end - start + step_ns - 1) // step_ns > 100_000:
        raise BagError(
            "Replay would exceed 100000 frames. Select a shorter range or larger step."
        )
    state = _ReplayState(
        bag, start, settings, use_log_time_as_header_clock, log_signatures
    )
    next_tick = min(start + step_ns, end)
    single_topic = (
        next(iter(selected)) if selected is not None and len(selected) == 1 else None
    )
    with (
        companion_path.open("rb")
        if companion_path is not None
        else nullcontext(None) as stream
    ):
        graphs = (
            _CompanionGraph(_graph_records(stream, check_cancelled), graph_max_age_ns)
            if stream is not None
            else None
        )
        for record in read_records(
            bag.source, topic=single_topic, start_ns=start, end_ns=end
        ):
            check_cancelled()
            if not isinstance(record, BagMessage) or (
                selected is not None and record.channel.topic not in selected
            ):
                continue
            while next_tick <= record.log_ns:
                check_cancelled()
                yield state.frame(next_tick, graphs.at(next_tick) if graphs else None)
                next_tick = min(next_tick + step_ns, end)
            state.consume(record)
        while next_tick < end:
            check_cancelled()
            yield state.frame(next_tick, graphs.at(next_tick) if graphs else None)
            next_tick = min(next_tick + step_ns, end)
        check_cancelled()
        bag._check_source()
        final_graph = graphs.at(end) if graphs else None
        if graphs:
            graphs.validate_remaining()
        yield state.frame(end, final_graph)
