"""Compose transformations where the observed TF graph supports a lookup."""

import math
from collections import deque
from typing import Literal

from pydantic import AwareDatetime, Field

from lens_core.models import Contract, TfSnapshot, TfTransform

Vector = tuple[float, float, float]
Quaternion = tuple[float, float, float, float]
IDENTITY = TfTransform(translation=(0, 0, 0), rotation=(0, 0, 0, 1))


class TransformQuery(Contract):
    source_frame: str = Field(min_length=1)
    target_frame: str = Field(min_length=1)
    at: AwareDatetime | None = None


class TransformResult(Contract):
    status: Literal[
        "ok",
        "unknown_frame",
        "disconnected",
        "ambiguous",
        "unavailable_at_time",
        "missing_transform",
    ]
    path: list[str] = Field(default_factory=list)
    affected_frame: str | None = None
    transform: TfTransform | None = None


def _unit(q: Quaternion) -> Quaternion:
    norm = math.hypot(*q)
    if norm == 0 or not math.isfinite(norm):
        raise ValueError("invalid quaternion")
    return q[0] / norm, q[1] / norm, q[2] / norm, q[3] / norm


def _product(a: Quaternion, b: Quaternion) -> Quaternion:
    x, y, z, w = a
    p, q, r, s = b
    return (
        w * p + x * s + y * r - z * q,
        w * q - x * r + y * s + z * p,
        w * r + x * q - y * p + z * s,
        w * s - x * p - y * q - z * r,
    )


def _conjugate(q: Quaternion) -> Quaternion:
    return -q[0], -q[1], -q[2], q[3]


def _rotate(q: Quaternion, v: Vector) -> Vector:
    result = _product(_product(q, (*v, 0)), _conjugate(q))
    return result[0], result[1], result[2]


def _invert(value: TfTransform) -> TfTransform:
    rotation = _conjugate(_unit(value.rotation))
    x, y, z = value.translation
    return TfTransform(translation=_rotate(rotation, (-x, -y, -z)), rotation=rotation)


def _compose(outer: TfTransform, inner: TfTransform) -> TfTransform:
    a, b = _unit(outer.rotation), _unit(inner.rotation)
    rotated = _rotate(a, inner.translation)
    x, y, z = outer.translation
    return TfTransform(
        translation=(x + rotated[0], y + rotated[1], z + rotated[2]),
        rotation=_unit(_product(a, b)),
    )


def lookup_transform(snapshot: TfSnapshot, query: TransformQuery) -> TransformResult:
    frames = {frame.id: frame for frame in snapshot.frames}
    parents = {child: frame.parent for child, frame in frames.items() if frame.parent}
    observed = set(frames) | set(parents.values())
    for name in (query.source_frame, query.target_frame):
        if name not in observed:
            return TransformResult(status="unknown_frame", affected_frame=name)
    neighbors: dict[str, list[str]] = {}
    for child, parent in parents.items():
        neighbors.setdefault(child, []).append(parent)
        neighbors.setdefault(parent, []).append(child)
    queue = deque([query.source_frame])
    predecessor: dict[str, str | None] = {query.source_frame: None}
    while queue:
        current = queue.popleft()
        for neighbor in neighbors.get(current, []):
            if neighbor not in predecessor:
                predecessor[neighbor] = current
                queue.append(neighbor)
    if query.target_frame not in predecessor:
        return TransformResult(status="disconnected")
    if sum(len(neighbors.get(name, [])) for name in predecessor) != 2 * (
        len(predecessor) - 1
    ):
        return TransformResult(status="ambiguous")
    path: list[str] = []
    cursor: str | None = query.target_frame
    while cursor is not None:
        path.append(cursor)
        cursor = predecessor[cursor]
    path.reverse()
    transform = IDENTITY
    for source, target in zip(path, path[1:]):
        inverse = parents.get(source) != target
        child = target if inverse else source
        frame = frames[child]
        if frame.conflicts:
            return TransformResult(status="ambiguous", path=path, affected_frame=child)
        # The retained snapshot carries one pose per edge. Historical interpolation needs a buffer.
        if (
            query.at is not None
            and not frame.is_static
            and frame.last_stamp != query.at
        ):
            return TransformResult(
                status="unavailable_at_time", path=path, affected_frame=child
            )
        if frame.latest_transform is None:
            return TransformResult(
                status="missing_transform", path=path, affected_frame=child
            )
        try:
            edge = (
                _invert(frame.latest_transform) if inverse else frame.latest_transform
            )
            transform = _compose(edge, transform)
        except ValueError:
            return TransformResult(
                status="missing_transform", path=path, affected_frame=child
            )
    return TransformResult(status="ok", path=path, transform=transform)
