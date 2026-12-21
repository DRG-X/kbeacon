"""Bounded local evidence shared by the REST and MCP read tools."""

import json
import re
from hashlib import sha256
from typing import Generic, Literal, TypeVar

from lens_core.models import Contract, Finding, Severity
from pydantic import ConfigDict, Field

from lens_server import documentation
from lens_server.knowledge import rule_references, search_entries

T = TypeVar("T", bound=Contract)
MAX_RESULT_BYTES = 8192


class SearchRequest(Contract):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=256, pattern=r"\S")
    distro: str | None = Field(default=None, max_length=32, pattern=r"^[a-z]+$")
    cursor: str | None = Field(default=None, max_length=64)


class RuleRequest(Contract):
    model_config = ConfigDict(extra="forbid")
    rule_id: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{0,62}$")
    cursor: str | None = Field(default=None, max_length=64)


class KnowledgeHit(Contract):
    id: str
    title: str
    distros: list[str]
    related_rules: list[str]
    causes: list[str]
    checks: list[str]
    fixes: list[str]
    links: list[str]
    document: documentation.Reference | None = None


class RuleHit(Contract):
    id: str
    rule_id: str
    severity: Severity
    status: Literal["open", "muted", "resolved", "ack"]
    title: str
    summary: str
    evidence_ids: list[str]


class EvidencePage(Contract, Generic[T]):
    evidence_id: str
    items: list[T]
    truncated: bool
    next_cursor: str | None
    error: (
        Literal["invalid_cursor", "item_too_large", "unknown_rule", "no_snapshot"]
        | None
    ) = None


def page(scope: str, items: list[T], cursor: str | None) -> EvidencePage[T]:
    # Bind a cursor to the result set so a live refresh cannot silently splice
    # two different diagnoses. The digest is an identifier, not a credential.
    identity = sha256(scope.encode())
    for item in items:
        identity.update(item.model_dump_json().encode())
    key = identity.hexdigest()[:24]
    start = 0
    result: EvidencePage[T] = EvidencePage(
        evidence_id=f"ev_{key}_0", items=[], truncated=False, next_cursor=None
    )
    if cursor is not None:
        prefix, _, offset = cursor.partition(".")
        if (
            prefix != key
            or not offset.isascii()
            or not offset.isdecimal()
            or not 0 < int(offset) < len(items)
        ):
            result.error = "invalid_cursor"
            return result
        start = int(offset)
        result.evidence_id = f"ev_{key}_{start}"
    for index in range(start, len(items)):
        result.items.append(items[index])
        more = index + 1 < len(items)
        result.truncated = more
        result.next_cursor = f"{key}.{index + 1}" if more else None
        # MCP also renders indented text. Account for escapes in that form.
        if len(json.dumps(result.model_dump(mode="json"), indent=2)) > MAX_RESULT_BYTES:
            result.items.pop()
            result.truncated = True
            if not result.items:
                result.error = "item_too_large"
                result.next_cursor = None
            else:
                result.next_cursor = f"{key}.{index}"
            break
    return result


def search_knowledge(body: SearchRequest) -> EvidencePage[KnowledgeHit]:
    results = [
        KnowledgeHit(
            id=entry.id,
            title=entry.title,
            distros=sorted(entry.distros),
            related_rules=entry.related_rules,
            causes=entry.causes,
            checks=entry.checks,
            fixes=entry.fixes,
            links=entry.links,
        )
        for entry in search_entries(body.query, body.distro)
    ]
    rule = re.search(r"\b[a-z]+-[0-9]{3}\b", body.query, re.I)
    references = (
        rule_references(rule.group().upper(), body.distro)
        if rule
        else documentation.search(body.query, body.distro)
    )
    # Keep the first catalogue match first and surface documentation on page one.
    results[1:1] = [
        KnowledgeHit(
            id=ref.id,
            title=ref.title,
            distros=[body.distro] if body.distro else [],
            related_rules=[],
            causes=[],
            checks=[],
            fixes=[],
            links=[ref.url],
            document=ref,
        )
        for ref in references
    ]
    return page(body.model_dump_json(exclude={"cursor"}), results, body.cursor)


def rule_results(
    scope: str, findings: list[Finding], cursor: str | None
) -> EvidencePage[RuleHit]:
    results = [
        RuleHit(
            id=item.id,
            rule_id=item.rule_id,
            severity=item.severity,
            status=item.status,
            title=item.title,
            summary=item.summary,
            evidence_ids=[entry.id for entry in item.evidence],
        )
        for item in findings
    ]
    return page(scope, results, cursor)
