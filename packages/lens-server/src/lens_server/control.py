"""Bounded commands for an observation session."""

from collections import deque
from threading import Lock
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from lens_core.models import Contract, MonitorMode
from pydantic import Field, StringConstraints

FieldPath = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[a-zA-Z][a-zA-Z_0-9]*(\[[0-9]{1,6}\])*(\.[a-zA-Z][a-zA-Z_0-9]*(\[[0-9]{1,6}\])*)*$",
    ),
]


class MonitorRequest(Contract):
    mode: MonitorMode
    fields: list[FieldPath] = Field(default_factory=list, max_length=8)


class MonitorCommand(MonitorRequest):
    type: Literal["set_monitor_mode"] = "set_monitor_mode"
    topic: str


class CommandBroker:
    def __init__(self) -> None:
        self._lock = Lock()
        self._pending: dict[str, deque[MonitorCommand]] = {}

    def put(self, source: str, command: MonitorCommand) -> bool:
        with self._lock:
            pending = self._pending.setdefault(source, deque())
            if len(pending) >= 32:
                return False
            pending.append(command)
            return True

    def take(self, source: str) -> list[MonitorCommand]:
        with self._lock:
            return list(self._pending.pop(source, ()))


def check_origin(request: Request, *, authenticated: bool) -> None:
    origin = request.headers.get("origin")
    same_origin = f"{request.url.scheme}://{request.headers.get('host')}"
    if origin != same_origin and (origin is not None or not authenticated):
        raise HTTPException(403, "Use the same-origin dashboard or authenticate")
