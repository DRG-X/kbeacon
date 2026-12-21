"""Aligned comparison metrics shared by the bag index and HTTP API."""

from typing import Generic, Literal, TypeVar

from lens_core.models import Contract

Nanoseconds = TypeVar("Nanoseconds", int, str)


class BagAlignment(Contract, Generic[Nanoseconds]):
    mode: Literal["relative", "event"]
    baseline_anchor_ns: Nanoseconds
    candidate_anchor_ns: Nanoseconds
    start_ns: Nanoseconds
    end_ns: Nanoseconds


class TopicWindow(Contract, Generic[Nanoseconds]):
    messages: int
    payload_bytes: int
    gaps: int
    rate_hz: float | None
    first_offset_ns: Nanoseconds | None
    last_offset_ns: Nanoseconds | None


class TopicComparison(Contract, Generic[Nanoseconds]):
    topic: str
    message_type: str
    baseline: TopicWindow[Nanoseconds] | None
    candidate: TopicWindow[Nanoseconds] | None
    messages_delta: int | None
    gaps_delta: int | None
    rate_delta_hz: float | None


class FindingCountComparison(Contract):
    rule_id: str
    baseline: int
    candidate: int
    delta: int


class SignalStatistics(Contract):
    count: int
    minimum: float | None = None
    maximum: float | None = None
    mean: float | None = None
    stddev: float | None = None
    issue: str | None = None


class SignalComparison(Contract):
    field: str
    baseline: SignalStatistics
    candidate: SignalStatistics


class BagComparison(Contract, Generic[Nanoseconds]):
    baseline_bag_id: str
    candidate_bag_id: str
    alignment: BagAlignment[Nanoseconds]
    topics: list[TopicComparison[Nanoseconds]]
    findings: list[FindingCountComparison]
    signals: list[SignalComparison]
