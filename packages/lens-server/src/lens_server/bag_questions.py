"""HTTP contracts for bag questions and lossless browser evidence."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from lens_core.bag_query import Aggregation
from lens_core.models import Contract
from pydantic import Field, field_validator

if TYPE_CHECKING:
    from lens_bags import BagAnswer, BagQueryResult


class BagQuestion(Contract):
    question: str = Field(min_length=1, max_length=2_000)

    @field_validator("question")
    @classmethod
    def require_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Provide a question")
        return value.strip()


class BagQuerySelection(Contract):
    aggregation: Aggregation
    topic: str
    field: str | None
    start_ns: str | None
    end_ns: str | None


class BagQueryEvidence(Contract):
    id: str
    bag_id: str
    query: BagQuerySelection
    value: int | float | str | None
    sample_count: int
    query_start_ns: str
    query_end_ns: str
    start_ns: str
    end_ns: str
    issue: str | None

    @classmethod
    def from_result(cls, result: BagQueryResult) -> BagQueryEvidence:
        query = result.query
        value = result.value
        return cls(
            id=result.id,
            bag_id=result.bag_id,
            query=BagQuerySelection(
                aggregation=query.aggregation,
                topic=query.topic,
                field=query.field,
                start_ns=None if query.start_ns is None else str(query.start_ns),
                end_ns=None if query.end_ns is None else str(query.end_ns),
            ),
            value=str(value)
            if value is not None and query.aggregation in {"first", "last"}
            else value,
            sample_count=result.sample_count,
            query_start_ns=str(result.query_start_ns),
            query_end_ns=str(result.query_end_ns),
            start_ns=str(result.start_ns),
            end_ns=str(result.end_ns),
            issue=result.issue,
        )


class BagQuestionAnswer(Contract):
    status: Literal["answered", "unsupported", "unavailable"]
    answer: str
    evidence: list[BagQueryEvidence]
    tool_calls: list[str]
    unknowns: list[str]

    @classmethod
    def from_answer(cls, answer: BagAnswer) -> BagQuestionAnswer:
        return cls(
            status=answer.status,
            answer=answer.answer,
            evidence=[BagQueryEvidence.from_result(item) for item in answer.evidence],
            tool_calls=answer.tool_calls,
            unknowns=answer.unknowns,
        )
