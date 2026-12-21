"""Rule metadata and construction of consistent, evidence-backed findings."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import JsonValue

from lens_core.models import Category, CodeRef, Evidence, Finding, Fix, Severity
from lens_core.rules.context import RuleContext

RuleInput = Literal["LIVE", "LOG", "CODE", "BAG", "ENV"]
EvidenceKind = Literal["table", "series", "text", "log", "bag_range"]


@dataclass(frozen=True)
class Rule:
    id: str
    category: Category
    severity: Severity
    inputs: tuple[RuleInput, ...]
    run: Callable[["Rule", RuleContext], list[Finding]]

    def evaluate(self, ctx: RuleContext) -> list[Finding]:
        return self.run(self, ctx)

    def finding(
        self,
        ctx: RuleContext,
        *,
        entities: list[str],
        title: str,
        summary: str,
        evidence: JsonValue,
        fix: str,
        confidence: float = 1,
        severity: Severity | None = None,
        evidence_kind: EvidenceKind = "table",
        evidence_label: str = "observation",
        detail_key: str = "",
        code_refs: list[CodeRef] | None = None,
    ) -> Finding:
        identity = (
            [self.id, entities, detail_key] if detail_key else [self.id, entities]
        )
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        return Finding(
            id=fingerprint,
            rule_id=self.id,
            category=self.category,
            severity=severity or self.severity,
            title=title,
            summary=summary,
            entities=entities,
            evidence=[
                Evidence(
                    id=f"{fingerprint}:{evidence_label}",
                    kind=evidence_kind,
                    payload=evidence,
                )
            ],
            code_refs=code_refs or [],
            fixes=[
                Fix(
                    id=f"{fingerprint}:review",
                    title=fix,
                    kind="config",
                    risk="med",
                    confidence=confidence,
                )
            ],
            confidence=confidence,
            first_seen=ctx.snapshot.ts,
            last_seen=ctx.snapshot.ts,
            source_id=ctx.snapshot.source_id,
        )
