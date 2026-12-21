"""Load the bundled, reviewed ROS log patterns for local evaluation."""

import re
from functools import lru_cache
from pathlib import Path

import yaml
from lens_core.models import QoS, Severity
from lens_core.qos_advice import QosRole
from lens_core.rules.context import LogSignature
from pydantic import BaseModel, Field, TypeAdapter

from lens_server import documentation


class Entry(BaseModel):
    id: str
    title: str
    category: str
    related_rules: list[str]
    checks: list[str]
    links: list[str]
    patterns: list[str] = Field(default_factory=list)
    causes: list[str]
    fixes: list[str]
    distros: frozenset[str] = frozenset()
    severity: Severity | None = None


@lru_cache(maxsize=1)
def qos_profiles() -> dict[QosRole, QoS]:
    profile = Path(__file__).with_name("qos_profiles.yaml")
    if not profile.is_file():
        profile = Path(__file__).resolve().parents[4] / "kb" / "qos_profiles.yaml"
    return TypeAdapter(dict[QosRole, QoS]).validate_python(
        yaml.safe_load(profile.read_text(encoding="utf-8"))
    )


@lru_cache(maxsize=1)
def catalogue() -> tuple[Entry, ...]:
    files = Path(__file__).with_name("kb")
    if not files.is_dir():
        files = Path(__file__).resolve().parents[4] / "kb" / "errors"
    return tuple(
        Entry.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in sorted(files.glob("*.yaml"))
    )


@lru_cache(maxsize=1)
def log_signatures() -> tuple[LogSignature, ...]:
    return tuple(
        LogSignature(
            id=entry.id,
            pattern=pattern,
            explanation=" ".join(entry.causes),
            fix=entry.fixes[0]
            if entry.fixes
            else "Inspect the logged subsystem and reproduce in isolation.",
            severity=entry.severity,
            distros=entry.distros,
        )
        for entry in catalogue()
        for pattern in entry.patterns
        if pattern
    )


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+(?:-[0-9]{3})?", text.casefold()))


@lru_cache(maxsize=1)
def _index() -> dict[str, dict[int, int]]:
    postings: dict[str, dict[int, int]] = {}
    for index, entry in enumerate(catalogue()):
        for weight, fields in (
            (1, [*entry.causes, *entry.checks, *entry.fixes]),
            (3, [entry.title, entry.category, entry.id]),
            (8, entry.related_rules),
        ):
            for term in _words(" ".join(fields)):
                postings.setdefault(term, {})[index] = weight
    return postings


def search_entries(query: str, distro: str | None) -> list[Entry]:
    """Rank local guidance, keeping distro-specific entries in their own scope."""
    scores: dict[int, int] = {}
    terms = _words(query)
    rule_ids = {term for term in terms if re.fullmatch(r"[a-z]+-[0-9]{3}", term)}
    entries = catalogue()
    for term in terms:
        for index, weight in _index().get(term, {}).items():
            entry = entries[index]
            if distro and entry.distros and distro not in entry.distros:
                continue
            if rule_ids and not rule_ids.intersection(
                r.lower() for r in entry.related_rules
            ):
                continue
            scores[index] = scores.get(index, 0) + weight
    order = sorted(
        scores,
        key=lambda i: (
            entries[i].id != query.strip().casefold(),
            -scores[i],
            entries[i].id,
        ),
    )
    return [entries[i] for i in order]


def rule_references(rule: str, distro: str | None) -> list[documentation.Reference]:
    # Only a page explicitly cited by the authored rule can supplement it.
    entries = search_entries(rule, distro)
    if not entries or rule.upper() not in entries[0].related_rules:
        return []
    entry = entries[0]
    pages = frozenset(
        url.partition("#")[0].rsplit("/", 1)[-1]
        for url in entry.links
        if url.startswith("https://docs.ros.org/en/")
    )
    if not pages:
        return []
    return documentation.search(f"{entry.category} {entry.title}", distro, pages=pages)[
        :1
    ]
