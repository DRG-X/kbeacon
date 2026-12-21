"""Answer supported recording questions locally from one validated bag query."""

import re
from collections.abc import Callable
from decimal import Decimal
from typing import Literal

from lens_core.models import Contract

from lens_bags.index import IndexedBag, _connect
from lens_bags.query import Aggregation, BagQuery, BagQueryResult, bag_query
from lens_bags.reader import BagError

_SECOND = 1_000_000_000
_TOPIC = r"/[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*"
_FIELD = r"[A-Za-z][A-Za-z0-9_]*(?:\[[0-9]{1,10}\])*"
_SELECTOR = re.compile(
    rf"(?<![\w/])({_TOPIC})(?::({_FIELD}(?:\.{_FIELD})*))?(?![\w/:\[\]]|\.[A-Za-z])"
)
_NUMBER = r"(?:[0-9]{1,10}(?:\.[0-9]{1,9})?|\.[0-9]{1,9})"
_UNITS = r"(?:s|sec(?:ond)?s?)\b"
_BETWEEN = re.compile(
    rf"\b(?:from|between)\s+({_NUMBER})(?:\s*{_UNITS})?\s+(?:to|and)\s+({_NUMBER})\s*{_UNITS}",
    re.IGNORECASE,
)
_BOUND = re.compile(
    rf"\b(?:over\s+)?(the\s+first|before|after|since)\s+({_NUMBER})\s*{_UNITS}",
    re.IGNORECASE,
)
_UNSUPPORTED = re.compile(
    r"\b(?:why|because|caused?|correlat\w*|compar\w*|above|below|greater|fewer|"
    r"under|over|unless|except|exclud\w*|threshold|until|throughout|before|after|"
    r"between|seconds?|minutes?|milliseconds?|hours?)\b",
    re.IGNORECASE,
)
_METRICS: dict[Aggregation, str] = {
    "count": r"\b(?:how many|number of|count)\b",
    "rate": r"\b(?:rate|frequency|how fast|how often|hz)\b",
    "first": r"\b(?:first|begin|start(?:ed)?|earliest)\b",
    "last": r"\b(?:last|end(?:ed)?|latest|final)\b",
    "gaps": r"\b(?:gaps?|dropouts?)\b",
    "min": r"\b(?:min(?:imum)?|lowest|smallest)\b",
    "max": r"\b(?:max(?:imum)?|highest|largest|peak)\b",
    "mean": r"\b(?:mean|average)\b",
    "std": r"\b(?:standard deviation|std(?:dev)?)\b",
    "p50": r"\b(?:p50|median|50th percentile)\b",
    "p95": r"\b(?:p95|95th percentile)\b",
    "p99": r"\b(?:p99|99th percentile)\b",
}
_SUGGESTION = (
    "Ask for a count, rate, first or last message, gap count, or numeric field "
    "statistic. Name one topic or field, such as /topic or /topic:message.field."
)


class BagAnswer(Contract):
    status: Literal["answered", "unsupported", "unavailable"]
    answer: str
    evidence: list[BagQueryResult]
    tool_calls: list[str]
    unknowns: list[str]


def _relative_ns(seconds: str) -> int:
    return int(Decimal(seconds) * _SECOND)


def _parse(question: str, origin: int) -> BagQuery | None:
    selectors = list(_SELECTOR.finditer(question))
    if len(selectors) != 1:
        return None
    selector = selectors[0]
    topic, field = selector.groups()
    text = question[: selector.start()] + " " + question[selector.end() :]
    ranges = list(_BETWEEN.finditer(text)) + list(_BOUND.finditer(text))
    if len(ranges) > 1:
        return None
    start = end = None
    if ranges:
        window = ranges[0]
        first, second = window.groups()
        second_ns = origin + _relative_ns(second)
        if window.re is _BETWEEN:
            start, end = origin + _relative_ns(first), second_ns
        elif first.lower() in {"after", "since"}:
            start = second_ns + (1 if first.lower() == "after" else 0)
        else:
            end = second_ns
        text = text[: window.start()] + " " + text[window.end() :]
    if (
        _UNSUPPORTED.search(text)
        or re.search(r"(?<!\w)[0-9]+(?:\.[0-9]+)?\s*%", text)
        or re.search(r"\b(?:at|from|around|within)\s+[+-]?[0-9]", text, re.IGNORECASE)
    ):
        return None
    metrics = [
        metric
        for metric, pattern in _METRICS.items()
        if re.search(pattern, text, re.IGNORECASE)
    ]
    if "gaps" in metrics and "count" in metrics:
        metrics.remove("count")
    if (
        "mean" in metrics
        and "rate" in metrics
        and re.search(r"\b(?:mean|average)\s+(?:rate|frequency)\b", text, re.IGNORECASE)
    ):
        metrics.remove("mean")
    if len(metrics) != 1:
        return None
    return BagQuery(
        aggregation=metrics[0], topic=topic, field=field, start_ns=start, end_ns=end
    )


def _describe(result: BagQueryResult, origin: int) -> str:
    query, value = result.query, result.value
    if query.aggregation in {"first", "last"}:
        assert isinstance(value, int)
        elapsed = Decimal(value - origin) / _SECOND
        return f"The {query.aggregation} recorded {query.topic} message was at {elapsed:f} s from the start."
    if query.aggregation == "rate":
        return f"The observed {query.topic} rate was {value:.9g} Hz."
    if query.aggregation == "gaps":
        noun = "gap" if value == 1 else "gaps"
        return f"{query.topic} had {value} recorded {noun} in that interval."
    if query.aggregation == "count":
        noun = "message" if value == 1 else "messages"
        if query.field is None:
            return f"{query.topic} had {value} recorded {noun} in that interval."
        noun = "sample" if value == 1 else "samples"
        return f"{query.topic}:{query.field} had {value} finite numeric {noun} in that interval."
    label = (
        "population standard deviation"
        if query.aggregation == "std"
        else query.aggregation
    )
    return f"The {label} of {query.topic}:{query.field} was {value:.9g}."


def answer_bag_question(
    bag: IndexedBag,
    question: str,
    *,
    select_metric: Callable[[str, bool], Aggregation | None] | None = None,
) -> BagAnswer:
    """Turn a supported question into a single read-only query with cited evidence."""
    if not question.strip() or len(question) > 2_000:
        raise BagError("Provide a question of 1 to 2,000 characters")
    with _connect(bag.index_path, read_only=True) as db:
        origin, _ = bag._bounds(db)
    query = _parse(question, origin)
    provider_selected = False
    if query is None and select_metric is not None:
        selectors = list(_SELECTOR.finditer(question))
        if len(selectors) == 1:
            selector = selectors[0]
            topic, field = selector.groups()
            intent = (
                question[: selector.start()]
                + "[selected signal]"
                + question[selector.end() :]
            )
            # The provider may choose a measurement. Ranges and causal claims stay
            # within the deterministic grammar and cannot come from model output.
            if (
                not _UNSUPPORTED.search(intent)
                and not re.search(r"(?<!\w)[0-9]", intent)
                and any(item.name == topic for item in bag.summary().topics)
            ):
                metric = select_metric(intent, field is not None)
                if metric is not None:
                    query = BagQuery(aggregation=metric, topic=topic, field=field)
                    provider_selected = True
    if query is None:
        return BagAnswer(
            status="unsupported",
            answer="I could not identify a supported bag measurement in the question.",
            evidence=[],
            tool_calls=[],
            unknowns=[_SUGGESTION],
        )
    try:
        result = bag_query(bag, query)
    except ValueError as error:
        return BagAnswer(
            status="unavailable",
            answer="The requested measurement is unavailable.",
            evidence=[],
            tool_calls=["bag_query"],
            unknowns=[str(error)],
        )
    if result.value is None:
        return BagAnswer(
            status="unavailable",
            answer="The requested measurement is unavailable.",
            evidence=[result],
            tool_calls=["bag_query"],
            unknowns=[result.issue] if result.issue else [],
        )
    return BagAnswer(
        status="answered",
        answer=_describe(result, origin),
        evidence=[result],
        tool_calls=["provider_intent", "bag_query"]
        if provider_selected
        else ["bag_query"],
        unknowns=[],
    )
