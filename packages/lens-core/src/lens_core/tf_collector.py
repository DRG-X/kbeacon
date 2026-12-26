"""Observe dynamic and static TF poses and their bounded timestamp ranges."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from lens_core.models import TfFrame, TfSnapshot, TfTransform

TF_TOPICS = ("/tf", "/tf_static")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_HISTORY_SECONDS = 10.0
_MAX_FRAMES = 4096


@dataclass
class _Frame:
    history: deque[tuple[float, int]] = field(default_factory=lambda: deque(maxlen=128))
    parents: dict[str, float] = field(default_factory=dict)
    parent: str | None = None
    stamp_ns: int = 0
    pose: TfTransform | None = None
    rate_hz: float | None = None
    motion: deque[float] = field(default_factory=lambda: deque(maxlen=8))

    def trim(self, now: float) -> None:
        while self.history and self.history[0][0] < now - _HISTORY_SECONDS:
            self.history.popleft()
        while self.motion and self.motion[0] < now - _HISTORY_SECONDS:
            self.motion.popleft()
        self.parents = {
            parent: arrival
            for parent, arrival in self.parents.items()
            if arrival >= now - _HISTORY_SECONDS or parent == self.parent
        }


class TransformReader:
    def __init__(self) -> None:
        self._streams: dict[str, dict[str, _Frame]] = {topic: {} for topic in TF_TOPICS}

    def receive(self, topic: str, message: Any, arrival: float) -> bool:
        """Consume a standard TFMessage from either ROS or a Rosbags typestore."""
        frames = self._streams[topic]
        retained = True
        for item in message.transforms:
            name = item.child_frame_id
            if not name or len(name) > 256:
                retained = False
                continue
            frame = frames.get(name)
            if frame is None:
                if len(frames) >= _MAX_FRAMES:
                    retained = False
                    continue
                frame = frames[name] = _Frame()
            stamp = item.header.stamp
            stamp_ns = stamp.sec * 1_000_000_000 + stamp.nanosec
            parent = item.header.frame_id[:256]
            if len(parent) < len(item.header.frame_id):
                retained = False
            if len(frame.parents) >= 16 and parent not in frame.parents:
                del frame.parents[min(frame.parents, key=frame.parents.__getitem__)]
                retained = False
            frame.parents[parent] = arrival
            if not frame.history or frame.history[-1][0] != arrival:
                frame.history.append((arrival, stamp_ns))
            frame.parent = parent or None
            position = item.transform.translation
            orientation = item.transform.rotation
            translation = (position.x, position.y, position.z)
            rotation = (orientation.x, orientation.y, orientation.z, orientation.w)
            pose = (
                TfTransform(translation=translation, rotation=rotation)
                if all(math.isfinite(value) for value in (*translation, *rotation))
                else None
            )
            if (
                frame.pose is not None
                and pose is not None
                and pose != frame.pose
                and stamp_ns > frame.stamp_ns
            ):
                frame.motion.append(arrival)
            frame.pose = pose
            frame.stamp_ns = stamp_ns
        return retained

    def snapshot(
        self, now: float, clock: Callable[[str], int | None], topics: set[str]
    ) -> TfSnapshot:
        for topic, frames in self._streams.items():
            if topic not in topics:
                frames.clear()
        dynamic = self._streams["/tf"]
        static = self._streams["/tf_static"]
        states = []
        for name in sorted(dynamic.keys() | static.keys()):
            streams = [topic for topic, items in self._streams.items() if name in items]
            topic = streams[0]
            frame = self._streams[topic][name]
            parents: set[str] = set()
            for observed in streams:
                observed_frame = self._streams[observed][name]
                observed_frame.trim(now)
                parents.update(observed_frame.parents)
            span = (
                frame.history[-1][0] - frame.history[0][0]
                if len(frame.history) > 1
                else 0
            )
            is_static = topic == "/tf_static" and len(frame.motion) < 3
            if span > 0 and not is_static:
                frame.rate_hz = (len(frame.history) - 1) / span
            clock_ns = clock(topic) if not is_static else None
            earliest_ns = min((stamp for _, stamp in frame.history), default=None)
            states.append(
                TfFrame(
                    id=name,
                    parent=frame.parent,
                    is_static=is_static,
                    rate_hz=frame.rate_hz if not is_static else None,
                    last_stamp=_EPOCH + timedelta(microseconds=frame.stamp_ns // 1000),
                    earliest_stamp=(
                        _EPOCH + timedelta(microseconds=earliest_ns // 1000)
                        if earliest_ns is not None and not is_static
                        else None
                    ),
                    age_ms=(clock_ns - frame.stamp_ns) / 1e6
                    if clock_ns is not None
                    else None,
                    conflicts=sorted(parents - {frame.parent}),
                    observed_topics=streams,
                    latest_transform=frame.pose,
                )
            )
        return TfSnapshot(frames=states)
