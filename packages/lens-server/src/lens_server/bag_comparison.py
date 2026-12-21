"""Comparison request and lossless browser timestamps."""

from typing import Annotated

from lens_core.bag_comparison import BagComparison
from lens_core.models import Contract
from pydantic import BeforeValidator, Field

_BagId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_BagTime = Annotated[str, Field(pattern=r"^[0-9]{1,19}$")]
_Offset = Annotated[str, Field(pattern=r"^-?[0-9]{1,19}$")]
_Selector = Annotated[str, Field(min_length=1, max_length=1257)]
_ResponseTime = Annotated[str, BeforeValidator(str)]


class BagComparisonRequest(Contract):
    baseline_bag_id: _BagId
    candidate_bag_id: _BagId
    baseline_anchor_ns: _BagTime | None = None
    candidate_anchor_ns: _BagTime | None = None
    start_ns: _Offset | None = None
    end_ns: _Offset | None = None
    fields: list[_Selector] = Field(default_factory=list, max_length=64)


class BagComparisonResponse(BagComparison[_ResponseTime]):
    """Numeric evidence with nanoseconds encoded as decimal strings."""
