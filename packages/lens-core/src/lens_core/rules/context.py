"""Read-only input and configuration for deterministic diagnostics."""

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property

from lens_core.models import CodeRef, Endpoint, Severity, Snapshot, TopicStats


@dataclass(frozen=True)
class TimerRate:
    node: str
    topic: str
    message_type: str
    period_s: float
    source: CodeRef


@dataclass(frozen=True)
class RuleConfig:
    unpublished_s: float = 10
    unsubscribed_s: float = 30
    unserved_s: float = 10
    topic_name_distance: int = 2
    parameter_timeout_count: int = 3
    command_topics: frozenset[str] = frozenset({"/cmd_vel", "/cmd_vel_nav"})
    fire_and_forget_topics: frozenset[str] = frozenset(
        {"/rosout", "/diagnostics", "/tf", "/tf_static", "/parameter_events"}
    )
    mux_nodes: frozenset[str] = frozenset({"twist_mux"})
    header_offset_s: float = 1
    clock_jump_window_s: float = 10
    root_frames: frozenset[str] = frozenset({"map", "odom", "base_link"})
    required_frames: frozenset[str] = frozenset()
    static_frames: frozenset[str] = frozenset()
    stale_transform_ms: float = 1000
    stale_transform_periods: float = 5
    future_transform_ms: float = 100
    tf_rate_limit_hz: float = 1000
    tf_bandwidth_share: float = 0.50
    latched_topics: frozenset[str] = frozenset(
        {"/map", "/tf_static", "/robot_description"}
    )
    high_bandwidth_sensor_types: frozenset[str] = frozenset(
        {
            "sensor_msgs/msg/Image",
            "sensor_msgs/msg/CompressedImage",
            "sensor_msgs/msg/PointCloud2",
            "sensor_msgs/msg/LaserScan",
        }
    )
    reliable_sensor_message_bytes: float = 65_536
    reliable_sensor_bandwidth_bytes_s: float = 1_000_000
    expected_rates: Mapping[str, float] = field(default_factory=dict)
    learned_rates: Mapping[str, float] = field(default_factory=dict)
    periodic_topics: frozenset[str] = frozenset()
    timer_rates: tuple[TimerRate, ...] = ()
    timer_rate_fraction: float = 0.8
    rate_drop_fraction: float = 0.30
    jitter_cv: float = 0.30
    bandwidth_share: float = 0.30
    max_topic_bandwidth_bytes_s: float | None = None
    node_cpu_percent: float = 90
    node_cpu_min_seconds: float = 30
    host_memory_max_percent: float = 90
    log_signature_window_s: float = 10
    node_exit_error_window_s: float = 5
    log_window_s: float = 1
    logs_per_s: int = 50
    repeated_logs_per_s: int = 20


@dataclass(frozen=True)
class LogSignature:
    """A reviewed knowledge base signature for matching observed logs."""

    id: str
    pattern: str
    explanation: str
    fix: str
    severity: Severity | None = None
    distros: frozenset[str] = frozenset()
    compiled: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "compiled", re.compile(self.pattern))


@dataclass(frozen=True)
class RuleContext:
    snapshot: Snapshot
    settings: RuleConfig
    log_signatures: tuple[LogSignature, ...] = ()

    @cached_property
    def endpoints(self) -> dict[str, list[Endpoint]]:
        topics: dict[str, list[Endpoint]] = defaultdict(list)
        seen = set()
        for node in self.snapshot.nodes:
            for endpoint in node.endpoints:
                # Duplicate FQNs can show the same graph endpoint under multiple nodes.
                key = (
                    endpoint.kind,
                    endpoint.topic,
                    endpoint.type,
                    endpoint.gid,
                    endpoint.node_fqn,
                )
                if key not in seen:
                    topics[endpoint.topic].append(endpoint)
                    seen.add(key)
        return dict(sorted(topics.items()))

    @cached_property
    def publishers(self) -> dict[str, list[Endpoint]]:
        return {
            topic: pubs
            for topic, endpoints in self.endpoints.items()
            if (pubs := [ep for ep in endpoints if ep.kind == "pub"])
        }

    @cached_property
    def subscribers(self) -> dict[str, list[Endpoint]]:
        return {
            topic: subs
            for topic, endpoints in self.endpoints.items()
            if (subs := [ep for ep in endpoints if ep.kind == "sub"])
        }

    @cached_property
    def stats(self) -> dict[str, TopicStats]:
        selected = {}
        for topic in self.snapshot.topics:
            stats = topic.stats or max(
                topic.windows, key=lambda item: item.window_s, default=None
            )
            if stats is not None and stats.monitor_mode not in {"off", "on_demand"}:
                selected[topic.name] = stats
        return dict(sorted(selected.items()))

    @cached_property
    def header_frame_topics(self) -> dict[str, set[str]]:
        topics: dict[str, set[str]] = defaultdict(set)
        for topic, stats in self.stats.items():
            for header in stats.header_samples:
                if header.frame_id:
                    topics[header.frame_id].add(topic)
        return dict(topics)
