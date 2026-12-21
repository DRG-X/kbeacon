from dataclasses import dataclass
from typing import Literal

ConcurrencyCode = Literal["CONC-001", "CONC-002", "CONC-003", "CONC-004", "CONC-005"]
Group = tuple[str, Literal["exclusive", "reentrant"]]


@dataclass(frozen=True)
class ConcurrencyFinding:
    code: ConcurrencyCode
    detail: str
    line: int
    col: int
