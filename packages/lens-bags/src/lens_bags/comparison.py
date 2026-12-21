"""Align two recordings and compare measured evidence in their shared window."""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from lens_core.bag_comparison import (
    BagAlignment as _BagAlignment,
)
from lens_core.bag_comparison import (
    BagComparison as _BagComparison,
)
from lens_core.bag_comparison import (
    FindingCountComparison,
    SignalComparison,
    SignalStatistics,
)
from lens_core.bag_comparison import (
    TopicComparison as _TopicComparison,
)
from lens_core.bag_comparison import (
    TopicWindow as _TopicWindow,
)
from lens_core.models import Finding

from lens_bags.fields import NumericField, numeric_fields, read_numeric_rows
from lens_bags.index import BagSummary, IndexedBag, _connect
from lens_bags.reader import BagError

_SECOND = 1_000_000_000


BagAlignment = _BagAlignment[int]
TopicWindow = _TopicWindow[int]
TopicComparison = _TopicComparison[int]


class BagComparison(_BagComparison[int]):
    """Comparison evidence with integer nanoseconds for local consumers."""


@dataclass(slots=True)
class _Statistics:
    count: int = 0
    minimum: float = math.inf
    maximum: float = -math.inf
    scale: float = 1.0
    mean_scaled: float = 0.0
    squared_deviations_scaled: float = 0.0

    def add(self, value: float) -> None:
        self.count += 1
        self.minimum = min(self.minimum, value)
        self.maximum = max(self.maximum, value)
        if abs(value) > self.scale:
            ratio = self.scale / abs(value)
            self.mean_scaled *= ratio
            self.squared_deviations_scaled *= ratio * ratio
            self.scale = abs(value)
        normalized = value / self.scale
        delta = normalized - self.mean_scaled
        self.mean_scaled += delta / self.count
        self.squared_deviations_scaled += delta * (normalized - self.mean_scaled)

    def result(self, issue: str | None) -> SignalStatistics:
        if not self.count:
            return SignalStatistics(
                count=0,
                issue=issue or "No finite numeric samples in the aligned window",
            )
        normalized_variance = min(
            1.0, max(0.0, self.squared_deviations_scaled / self.count)
        )
        mean = self.mean_scaled * self.scale
        return SignalStatistics(
            count=self.count,
            minimum=self.minimum,
            maximum=self.maximum,
            mean=max(self.minimum, min(self.maximum, mean)),
            stddev=math.sqrt(normalized_variance) * self.scale,
            issue=issue,
        )


def _alignment(
    baseline: BagSummary,
    candidate: BagSummary,
    baseline_anchor_ns: int | None,
    candidate_anchor_ns: int | None,
    start_ns: int | None,
    end_ns: int | None,
) -> BagAlignment:
    left, right = baseline.bag, candidate.bag
    if not all(any(topic.count for topic in item.topics) for item in (left, right)):
        raise BagError("Both bags must contain recorded messages")
    if baseline_anchor_ns is None and candidate_anchor_ns is None:
        mode: Literal["relative", "event"] = "relative"
        baseline_anchor_ns, candidate_anchor_ns = left.start_ns, right.start_ns
    elif baseline_anchor_ns is None or candidate_anchor_ns is None:
        raise BagError("Provide both event anchors or use relative alignment")
    else:
        mode = "event"
        if not (
            left.start_ns <= baseline_anchor_ns <= left.end_ns
            and right.start_ns <= candidate_anchor_ns <= right.end_ns
        ):
            raise BagError("Each event anchor must fall inside its recording")
    start = max(
        left.start_ns - baseline_anchor_ns, right.start_ns - candidate_anchor_ns
    )
    end = min(left.end_ns - baseline_anchor_ns, right.end_ns - candidate_anchor_ns) + 1
    if start_ns is not None:
        start = max(start, start_ns)
    if end_ns is not None:
        end = min(end, end_ns)
    if start >= end:
        raise BagError("The aligned time range has no overlapping evidence")
    return BagAlignment(
        mode=mode,
        baseline_anchor_ns=baseline_anchor_ns,
        candidate_anchor_ns=candidate_anchor_ns,
        start_ns=start,
        end_ns=end,
    )


def _topics(
    bag: IndexedBag, start: int, end: int, anchor: int
) -> dict[tuple[str, str], TopicWindow]:
    with _connect(bag.index_path, read_only=True) as db:
        rows = db.execute(
            """WITH window_messages AS (
                   SELECT topic_id, count(*) AS messages, sum(size_bytes) AS payload_bytes,
                          min(timestamp_ns) AS first_ns, max(timestamp_ns) AS last_ns
                   FROM messages WHERE timestamp_ns >= ? AND timestamp_ns < ? GROUP BY topic_id
               ), window_gaps AS (
                   SELECT topic_id, count(*) AS gaps FROM gaps
                   WHERE start_ns >= ? AND end_ns < ? GROUP BY topic_id
               )
               SELECT name, msgtype, coalesce(messages, 0), coalesce(payload_bytes, 0),
                      coalesce(gaps, 0), first_ns, last_ns
               FROM topics LEFT JOIN window_messages ON id = window_messages.topic_id
               LEFT JOIN window_gaps ON id = window_gaps.topic_id""",
            [start, end, start, end],
        ).fetchall()
    return {
        (topic, msgtype): TopicWindow(
            messages=count,
            payload_bytes=payload_bytes,
            gaps=gaps,
            rate_hz=(count - 1) * _SECOND / (last - first)
            if first is not None and last > first
            else None,
            first_offset_ns=first - anchor if first is not None else None,
            last_offset_ns=last - anchor if last is not None else None,
        )
        for topic, msgtype, count, payload_bytes, gaps, first, last in rows
    }


def _overlaps(finding: Finding, start: int, end: int) -> bool:
    for evidence in finding.evidence:
        payload = evidence.payload
        if evidence.kind != "bag_range" or not isinstance(payload, dict):
            continue
        first, last = payload.get("start_ns"), payload.get("end_ns")
        if type(first) is int and type(last) is int and first < end and last >= start:
            return True
    return False


def _signals(
    bag: IndexedBag, fields: tuple[NumericField, ...], start: int, end: int
) -> list[SignalStatistics]:
    accumulators = [_Statistics() for _ in fields]
    issues: dict[str, str] = {}

    def record_issue(field: str, issue: str) -> None:
        issues.setdefault(field, issue)

    for _, _, values in read_numeric_rows(
        bag.source,
        fields,
        start,
        end,
        bag.ros_distro,
        bag.workspace,
        on_issue=record_issue,
    ):
        for accumulator, value in zip(accumulators, values):
            if value is not None:
                accumulator.add(value)
    return [
        item.result(issues.get(field.selector))
        for field, item in zip(fields, accumulators)
    ]


def compare_bags(
    baseline: IndexedBag,
    candidate: IndexedBag,
    *,
    baseline_anchor_ns: int | None = None,
    candidate_anchor_ns: int | None = None,
    start_ns: int | None = None,
    end_ns: int | None = None,
    fields: Sequence[str] = (),
) -> BagComparison:
    """Compare the overlapping half-open window in nanoseconds relative to the anchors.

    Findings count once per bag when their evidence range intersects the window.
    Topic rates use the first and last observed samples. Signal deviation uses the
    observed population. Missing topic or signal measurements stay explicit.
    """
    selections = numeric_fields(fields) if fields else ()
    baseline._check_source()
    candidate._check_source()
    alignment = _alignment(
        baseline.summary(),
        candidate.summary(),
        baseline_anchor_ns,
        candidate_anchor_ns,
        start_ns,
        end_ns,
    )
    origins = (alignment.baseline_anchor_ns, alignment.candidate_anchor_ns)
    ranges = [
        (origin + alignment.start_ns, origin + alignment.end_ns) for origin in origins
    ]
    left = _topics(baseline, *ranges[0], origins[0])
    right = _topics(candidate, *ranges[1], origins[1])
    topics = []
    for key in sorted(left.keys() | right.keys()):
        before, after = left.get(key), right.get(key)
        rate_delta = None
        if (
            before is not None
            and after is not None
            and before.rate_hz is not None
            and after.rate_hz is not None
        ):
            rate_delta = after.rate_hz - before.rate_hz
        topics.append(
            TopicComparison(
                topic=key[0],
                message_type=key[1],
                baseline=before,
                candidate=after,
                messages_delta=after.messages - before.messages
                if before and after
                else None,
                gaps_delta=after.gaps - before.gaps if before and after else None,
                rate_delta_hz=rate_delta,
            )
        )
    before_counts = Counter(
        item.rule_id for item in baseline.findings() if _overlaps(item, *ranges[0])
    )
    after_counts = Counter(
        item.rule_id for item in candidate.findings() if _overlaps(item, *ranges[1])
    )
    findings = [
        FindingCountComparison(
            rule_id=rule,
            baseline=before_counts[rule],
            candidate=after_counts[rule],
            delta=after_counts[rule] - before_counts[rule],
        )
        for rule in sorted(before_counts.keys() | after_counts.keys())
    ]
    signals = []
    if selections:
        before_signals = _signals(baseline, selections, *ranges[0])
        after_signals = _signals(candidate, selections, *ranges[1])
        signals = [
            SignalComparison(
                field=field.selector, baseline=before_stats, candidate=after_stats
            )
            for field, before_stats, after_stats in zip(
                selections, before_signals, after_signals
            )
        ]
    baseline._check_source()
    candidate._check_source()
    return BagComparison(
        baseline_bag_id=baseline.bag_id,
        candidate_bag_id=candidate.bag_id,
        alignment=alignment,
        topics=topics,
        findings=findings,
        signals=signals,
    )
