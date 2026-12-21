"""Bag query operations shared by the local API, index and MCP adapter."""

from typing import Literal

Aggregation = Literal[
    "count",
    "rate",
    "first",
    "last",
    "gaps",
    "min",
    "max",
    "mean",
    "std",
    "p50",
    "p95",
    "p99",
]
