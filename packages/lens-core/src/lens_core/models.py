"""Canonical v1 wire contracts shared by the recorder, API, and clients."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

SCHEMA_VERSION: Literal[1] = 1
CLOCK_MESSAGE_TYPE = "rosgraph_msgs/msg/Clock"


class Contract(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class QoS(Contract):
    reliability: Literal[
        "reliable", "best_effort", "system_default", "unknown", "best_available"
    ] = "unknown"
    durability: Literal[
        "transient_local", "volatile", "system_default", "unknown", "best_available"
    ] = "unknown"
    history: Literal["keep_last", "keep_all", "system_default", "unknown"] = "unknown"
    depth: int | None = Field(default=None, ge=0)
    deadline_ms: float | None = Field(default=None, ge=0)
    deadline_infinite: bool = False
    lifespan_ms: float | None = Field(default=None, ge=0)
    liveliness: Literal[
        "automatic", "manual_by_topic", "system_default", "unknown", "best_available"
    ] = "unknown"
    liveliness_lease_ms: float | None = Field(default=None, ge=0)
    liveliness_lease_infinite: bool = False


class Endpoint(Contract):
    node_fqn: str
    topic: str
    type: str
    kind: Literal["pub", "sub"]
    gid: str
    qos: QoS
    source_anchor: "CodeRef | None" = None


class CodeRef(Contract):
    file: str
    line: int = Field(ge=1)
    col: int = Field(ge=1)
    snippet: str
    confidence: float = Field(ge=0, le=1)


class Service(Contract):
    name: str
    types: list[str]


class Action(Contract):
    name: str
    types: list[str]


class NodeParameter(Contract):
    name: str
    value: JsonValue
    type: str | None = None


class ProcessCpuSample(Contract):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    interval_s: float = Field(ge=5, le=7.5)
    cpu_percent: float = Field(ge=0)


class Node(Contract):
    fqn: str
    name: str
    namespace: str
    pid: int | None = Field(default=None, gt=0)
    pid_confidence: float | None = Field(default=None, ge=0, le=1)
    lifecycle_state: str | None = None
    endpoints: list[Endpoint] = Field(default_factory=list)
    services: list[Service] = Field(default_factory=list)
    clients: list[Service] = Field(default_factory=list)
    action_servers: list[Action] = Field(default_factory=list)
    action_clients: list[Action] = Field(default_factory=list)
    source_anchor: CodeRef | None = None
    parameters: list[NodeParameter] = Field(default_factory=list)
    cpu_percent: float | None = Field(default=None, ge=0)
    memory_bytes: int | None = Field(default=None, ge=0)
    cpu_samples: tuple[ProcessCpuSample, ...] | None = Field(
        default=None, max_length=12
    )


class Gap(Contract):
    start: AwareDatetime
    end: AwareDatetime


class Latency(Contract):
    p50: float
    p95: float
    p99: float


MonitorMode = Literal["off", "rate_only", "header_latency", "field_sample", "on_demand"]


class HeaderSample(Contract):
    frame_id: str | None = None
    stamp_ns: int
    clock_ns: int | None = None


class TopicStats(Contract):
    topic: str
    window_approximate: bool = False
    window_s: float = Field(gt=0)
    hz_avg: float | None = Field(ge=0)
    hz_min: float | None = Field(ge=0)
    hz_max: float | None = Field(ge=0)
    jitter_cv: float | None = Field(ge=0)
    bw_bytes_s: float = Field(ge=0)
    msg_count: int = Field(ge=0)
    last_msg_age_ms: float | None = Field(ge=0)
    gaps: list[Gap] = Field(default_factory=list)
    latency_ms: Latency | None = None
    monitor_mode: MonitorMode
    header_samples: list[HeaderSample] = Field(default_factory=list)
    periodic: bool | None = None
    message_period_ms: float | None = Field(default=None, gt=0)


class TopicSample(Contract):
    ts: AwareDatetime
    value: JsonValue
    truncated: bool = False


class Topic(Contract):
    name: str
    types: list[str]
    stats: TopicStats | None = None
    windows: list[TopicStats] = Field(default_factory=list)
    samples: list[TopicSample] = Field(default_factory=list)


class TfTransform(Contract):
    translation: tuple[float, float, float]
    rotation: tuple[float, float, float, float]


class TfFrame(Contract):
    id: str
    parent: str | None = None
    is_static: bool
    rate_hz: float | None = Field(default=None, ge=0)
    last_stamp: AwareDatetime | None = None
    age_ms: float | None = None
    conflicts: list[str] = Field(default_factory=list)
    observed_topics: list[str] = Field(default_factory=list)
    latest_transform: TfTransform | None = None
    earliest_stamp: AwareDatetime | None = None


class TfSnapshot(Contract):
    frames: list[TfFrame] = Field(default_factory=list)


class ClockJump(Contract):
    previous_ns: str = Field(pattern=r"^-?[0-9]{1,19}$")
    current_ns: str = Field(pattern=r"^-?[0-9]{1,19}$")
    observed_at: AwareDatetime


class ClockState(Contract):
    sim_time_nodes: list[str] = Field(default_factory=list)
    system_time_nodes: list[str] = Field(default_factory=list)
    clock_publisher: str | None = None
    clock_present: bool | None = None
    backward_jump: ClockJump | None = None


class HostInterfaceCounters(Contract):
    name: str
    received_bytes: str = Field(pattern=r"^[0-9]{1,20}$")
    transmitted_bytes: str = Field(pattern=r"^[0-9]{1,20}$")


class HostState(Contract):
    cpu_percent: float | None = Field(default=None, ge=0)
    memory_bytes: int | None = Field(default=None, ge=0)
    memory_total_bytes: int | None = Field(default=None, gt=0)
    swap_used_bytes: int | None = Field(default=None, ge=0)
    swap_total_bytes: int | None = Field(default=None, ge=0)
    load_average: tuple[float, float, float] | None = None
    interfaces: list[HostInterfaceCounters] = Field(default_factory=list, max_length=64)
    observer_cpu_quota_cores: float | None = Field(default=None, gt=0)
    observer_cpu_throttled_periods: int | None = Field(default=None, ge=0)
    thermal_throttled_cpus: list[Annotated[int, Field(ge=0)]] | None = None


class GraphObservations(Contract):
    unpublished_since: dict[str, AwareDatetime] = Field(default_factory=dict)
    unsubscribed_since: dict[str, AwareDatetime] = Field(default_factory=dict)
    unserved_since: dict[str, AwareDatetime] = Field(default_factory=dict)
    parameter_service_timeouts: dict[str, int] = Field(default_factory=dict)
    disappeared_since: dict[str, AwareDatetime] = Field(default_factory=dict)


class LogEntry(Contract):
    ts: AwareDatetime
    node: str
    level: Literal["debug", "info", "warning", "error", "fatal", "unknown"]
    message: str
    source_anchor: CodeRef | None = None


DiagnosticTopic = Literal["/diagnostics", "/diagnostics_agg"]
DiagnosticLevel = Literal["ok", "warning", "error", "stale", "unknown"]
DIAGNOSTIC_TOPICS: tuple[DiagnosticTopic, ...] = ("/diagnostics", "/diagnostics_agg")
DIAGNOSTIC_MESSAGE_TYPE = "diagnostic_msgs/msg/DiagnosticArray"
MAX_DIAGNOSTICS_PER_TOPIC = 64
MAX_DIAGNOSTIC_NAME = 256
MAX_DIAGNOSTIC_MESSAGE = 512
MAX_DIAGNOSTIC_VALUES = 8
MAX_DIAGNOSTIC_KEY = 128
MAX_DIAGNOSTIC_VALUE = 256


class DiagnosticValue(Contract):
    key: str = Field(min_length=1, max_length=MAX_DIAGNOSTIC_KEY)
    value: str = Field(max_length=MAX_DIAGNOSTIC_VALUE)


class DiagnosticStatus(Contract):
    topic: DiagnosticTopic
    name: str = Field(min_length=1, max_length=MAX_DIAGNOSTIC_NAME)
    level: DiagnosticLevel
    message: str = Field(max_length=MAX_DIAGNOSTIC_MESSAGE)
    received_at: AwareDatetime
    values: list[DiagnosticValue] = Field(
        default_factory=list, max_length=MAX_DIAGNOSTIC_VALUES
    )


class ObserverBudget(Contract):
    max_cpu_percent: float = Field(default=5.0, gt=0)
    max_memory_bytes: int = Field(default=150_000_000, gt=0)
    max_bandwidth_bytes_s: int = Field(default=20_000_000, gt=0)


class MonitoringState(Contract):
    demoted_topics: list[str] = Field(default_factory=list)
    bandwidth_bytes_s: float | None = Field(default=None, ge=0)
    cpu_percent: float | None = Field(default=None, ge=0)
    memory_bytes: int | None = Field(default=None, ge=0)


class Snapshot(Contract):
    schema_version: Literal[1] = SCHEMA_VERSION
    source_id: str = Field(min_length=1)
    ts: AwareDatetime
    ros_distro: str
    rmw: str
    domain_id: int = Field(ge=0)
    env: dict[str, JsonValue] = Field(default_factory=dict)
    nodes: list[Node] = Field(default_factory=list)
    topics: list[Topic] = Field(default_factory=list)
    services: list[Service] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    tf: TfSnapshot = Field(default_factory=TfSnapshot)
    clock: ClockState = Field(default_factory=ClockState)
    host: HostState = Field(default_factory=HostState)
    observations: GraphObservations = Field(default_factory=GraphObservations)
    logs: list[LogEntry] = Field(default_factory=list)
    diagnostics: list[DiagnosticStatus] = Field(
        default_factory=list,
        max_length=MAX_DIAGNOSTICS_PER_TOPIC * len(DIAGNOSTIC_TOPICS),
    )
    monitoring: MonitoringState | None = None


class Evidence(Contract):
    id: str
    kind: Literal["table", "series", "text", "log", "bag_range"]
    payload: JsonValue


class Fix(Contract):
    id: str
    title: str
    kind: Literal["config", "code", "env", "command"]
    patch: str | None = None
    command: str | None = None
    risk: Literal["low", "med", "high"]
    confidence: float = Field(ge=0, le=1)


Category = Literal[
    "connectivity",
    "time",
    "qos",
    "tf",
    "performance",
    "concurrency",
    "config",
    "network",
    "logs",
    "bags",
]
Severity = Literal["critical", "error", "warning", "info"]


class Finding(Contract):
    id: str
    rule_id: str
    category: Category
    severity: Severity
    title: str
    summary: str
    entities: list[str]
    evidence: list[Evidence]
    code_refs: list[CodeRef] = Field(default_factory=list)
    fixes: list[Fix] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    first_seen: AwareDatetime
    last_seen: AwareDatetime
    occurrences: int = Field(default=1, ge=1)
    status: Literal["open", "ack", "muted", "resolved"] = "open"
    source_id: str


class CodeEntity(Contract):
    kind: str
    name_expr: str
    resolved_name: str | None = None
    msg_type: str | None = None
    qos: QoS | None = None
    callback_group: str | None = None
    file: str
    line: int = Field(ge=1)
    col: int = Field(ge=1)
    enclosing: str
    dynamic: bool
    confidence: float = Field(ge=0, le=1)


class BagTopic(Contract):
    name: str
    type: str
    count: int = Field(ge=0)
    recorded_qos: list[QoS] = Field(default_factory=list)


class BagIndex(Contract):
    bag_id: str
    path: str
    duration_s: float = Field(ge=0)
    topics: list[BagTopic]
    size_bytes: int = Field(ge=0)
    start_ns: int
    end_ns: int
    health: int | None = Field(default=None, ge=0, le=100)
