"""Use stable, comparable observations from an explicitly selected capture."""

from dataclasses import dataclass
from math import isfinite

from lens_core.models import Snapshot
from lens_core.rules.context import RuleConfig, RuleContext


@dataclass(frozen=True)
class _TopicRate:
    hz: float
    window_s: float
    node: str
    message_type: str


class RateBaseline:
    def __init__(self, snapshot: Snapshot) -> None:
        self._scope = snapshot.source_id, snapshot.ros_distro, snapshot.rmw
        self._captured = snapshot.ts
        context = RuleContext(snapshot, RuleConfig())
        self._topics: dict[str, _TopicRate] = {}
        for topic, stats in context.stats.items():
            pubs = context.publishers.get(topic, [])
            if (
                len(pubs) != 1
                or stats.hz_avg is None
                or not isfinite(stats.hz_avg)
                or stats.hz_avg <= 0
                or not isfinite(stats.window_s)
                or stats.window_s < 5
                or stats.msg_count < 5
                or stats.periodic is not True
                or stats.jitter_cv is None
                or not 0 <= stats.jitter_cv <= 0.1
            ):
                continue
            publisher = pubs[0]
            self._topics[topic] = _TopicRate(
                stats.hz_avg, stats.window_s, publisher.node_fqn, publisher.type
            )
        if not self._topics:
            raise ValueError(
                "The rate baseline needs a stable, observed single-publisher topic"
            )

    def matches_capture(self, snapshot: Snapshot) -> bool:
        scope = snapshot.source_id, snapshot.ros_distro, snapshot.rmw
        return scope == self._scope and snapshot.ts >= self._captured

    def settings(self, snapshot: Snapshot) -> RuleConfig:
        if not self.matches_capture(snapshot):
            return RuleConfig()
        context = RuleContext(snapshot, RuleConfig())
        learned = {}
        for topic, reference in self._topics.items():
            stats = context.stats.get(topic)
            pubs = context.publishers.get(topic, [])
            if (
                stats is not None
                and stats.hz_avg is not None
                and isfinite(stats.hz_avg)
                and isfinite(stats.window_s)
                and stats.window_s >= reference.window_s
                and len(pubs) == 1
                and (pubs[0].node_fqn, pubs[0].type)
                == (reference.node, reference.message_type)
            ):
                learned[topic] = reference.hz
        return RuleConfig(learned_rates=learned)
